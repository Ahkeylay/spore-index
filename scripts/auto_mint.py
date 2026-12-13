#!/usr/bin/env python3
"""
Meritocratic, traction-driven auto-minter for spore-index.

Instead of hardcoding a shortlist of "top" quantizers, this script discovers
GGUF repositories organically from three open signals:
  1. Trending / newly released GGUFs on Hugging Face (catches indie fine-tunes Day 1)
  2. Most downloaded & most liked GGUFs (pure user-action sorting)
  3. Community PR submissions in models.txt (anyone can submit a 1-line PR)

For each eligible repo not yet minted (or updated upstream), it runs:
  spore mint --from-hf <repo> --hf-quant <popular-quant> --key <pem> --out-dir manifests
and regenerates index.json ranked by live community traction.
"""

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


HF_API = "https://huggingface.co/api/models"
PREFERRED_QUANTS = ["Q4_K_M", "IQ4_XS", "Q6_K", "Q8_0"]


def fetch_json(url: str, token: str = "") -> list | dict:
    req = urllib.request.Request(url, headers={"User-Agent": "spore-index-autominter/1.0"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def collect_candidates(token: str, limit_per_feed: int = 25) -> dict[str, dict]:
    feeds = [
        f"{HF_API}?filter=gguf&sort=trendingScore&direction=-1&limit={limit_per_feed}",
        f"{HF_API}?filter=gguf&sort=downloads&direction=-1&limit={limit_per_feed}",
        f"{HF_API}?filter=gguf&sort=likes&direction=-1&limit={limit_per_feed}",
    ]
    merged: dict[str, dict] = {}
    for url in feeds:
        try:
            items = fetch_json(url, token)
        except Exception as exc:
            print(f"[warn] feed {url} failed: {exc}", file=sys.stderr)
            continue
        for item in items:
            repo_id = item.get("id", "")
            if not repo_id or "/" not in repo_id:
                continue
            if item.get("gated") or item.get("private"):
                continue
            cur = merged.get(repo_id, {})
            merged[repo_id] = {
                "repo": repo_id,
                "downloads": max(int(item.get("downloads", 0) or 0), cur.get("downloads", 0)),
                "likes": max(int(item.get("likes", 0) or 0), cur.get("likes", 0)),
                "trending": max(float(item.get("trendingScore", 0) or 0.0), cur.get("trending", 0.0)),
                "last_modified": item.get("lastModified") or cur.get("last_modified", ""),
                "source": "community-traction",
            }
    return merged


def load_community_submissions(models_file: Path, merged: dict[str, dict], token: str) -> None:
    if not models_file.exists():
        return
    for raw in models_file.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or "/" not in line:
            continue
        if line not in merged:
            meta = {"repo": line, "downloads": 0, "likes": 0, "trending": 100.0, "source": "community-pr"}
            try:
                info = fetch_json(f"{HF_API}/{urllib.parse.quote(line, safe='/')}", token)
                meta["downloads"] = int(info.get("downloads", 0) or 0)
                meta["likes"] = int(info.get("likes", 0) or 0)
                meta["trending"] = float(info.get("trendingScore", 0) or 0.0) + 50.0
                meta["last_modified"] = info.get("lastModified", "")
            except Exception:
                pass
            merged[line] = meta


def traction_score(c: dict) -> float:
    return c.get("trending", 0.0) * 150.0 + c.get("likes", 0) * 30.0 + c.get("downloads", 0) * 0.2


def repo_slug(repo_id: str) -> str:
    return repo_id.strip("/").replace("/", "__")


def mint_repo(spore_bin: str, repo_id: str, key_path: str, manifests_dir: Path, quant: str, hf_token: str) -> bool:
    cmd = [
        spore_bin, "mint",
        "--from-hf", repo_id,
        "--key", key_path,
        "--out-dir", str(manifests_dir),
    ]
    if quant:
        cmd.extend(["--hf-quant", quant])
    env = os.environ.copy()
    if hf_token:
        env["HF_TOKEN"] = hf_token
    print(f"[auto-mint] minting {repo_id} (quant={quant or 'all'})...")
    res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
    if res.returncode != 0:
        print(f"[auto-mint] skipped {repo_id}: {res.stderr.strip() or res.stdout.strip()}", file=sys.stderr)
        return False
    print(f"[auto-mint] minted {repo_id} successfully")
    return True


def rebuild_index_json(manifests_dir: Path, index_path: Path, traction_map: dict[str, dict]) -> None:
    entries = []
    for p in sorted(manifests_dir.glob("*.manifest.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            model_id = data.get("payload", {}).get("model_id", "")
        except Exception:
            model_id = ""
        meta = traction_map.get(model_id, {})
        entries.append((traction_score(meta), p.name))

    # Sort highest community traction first so index consumers naturally see
    # the most-used models & breakout fine-tunes at the top!
    entries.sort(key=lambda pair: (-pair[0], pair[1]))
    ordered_files = [name for _, name in entries]

    index_path.write_text(json.dumps(ordered_files, indent=2) + "\n", encoding="utf-8")
    print(f"[auto-mint] wrote {index_path} with {len(ordered_files)} verified manifest(s)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spore-bin", default="spore")
    ap.add_argument("--key", required=True, help="Path to Ed25519 signing key PEM")
    ap.add_argument("--manifests-dir", default="manifests")
    ap.add_argument("--models-file", default="models.txt")
    ap.add_argument("--index-file", default="index.json")
    ap.add_argument("--max-new", type=int, default=5, help="Max new repos to mint per scheduled run")
    ap.add_argument("--single-repo", default="", help="Optional single org/repo override")
    ap.add_argument("--quant", default="Q4_K_M", help="Default quant to mint for fast CI runs (empty = all)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    hf_token = os.environ.get("HF_TOKEN", "")
    manifests_dir = Path(args.manifests_dir)
    manifests_dir.mkdir(parents=True, exist_ok=True)

    candidates = collect_candidates(hf_token)
    load_community_submissions(Path(args.models_file), candidates, hf_token)

    if args.single_repo:
        ranked = [{"repo": args.single_repo, "downloads": 0, "likes": 0, "trending": 9999.0}]
    else:
        ranked = sorted(candidates.values(), key=traction_score, reverse=True)

    minted_this_run = 0
    for c in ranked:
        if minted_this_run >= args.max_new:
            break
        repo = c["repo"]
        manifest_file = manifests_dir / f"{repo_slug(repo)}.manifest.json"
        if manifest_file.exists() and not args.single_repo:
            continue
        if args.dry_run:
            print(f"[dry-run] would mint {repo} (score={traction_score(c):.1f}, DLs={c.get('downloads')}, likes={c.get('likes')})")
            minted_this_run += 1
            continue
        if mint_repo(args.spore_bin, repo, args.key, manifests_dir, args.quant, hf_token):
            minted_this_run += 1

    if not args.dry_run:
        rebuild_index_json(manifests_dir, Path(args.index_file), candidates)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
