# spore-index

Static, Git-hosted catalog of **Ed25519-signed GGUF release manifests** and **hybrid BEP-52 `.torrent` files** for [`spore`](https://github.com/Ahkeylay/spore).

## Browse Online
Enable **GitHub Pages** on `main` (root `/`) to serve `index.html` as a live searchable catalog with an interactive GPU VRAM slider and one-click `spore run` copy buttons.

## Layout
```text
index.json                       # Canonical list of relative manifest paths (manifests/<org>/<repo>.manifest.json)
index.html                       # Zero-backend GitHub Pages model catalog
manifests/<org>/<repo>.manifest.json
torrents/<org>/<repo>.torrent    # Verified against manifest v1 & v2 infohashes by clients
```

## Using With `spore`
This repo is the default `--index` for `spore`:

```sh
spore search
spore info <org>/<repo> --readme
spore run <org>/<repo>:auto -- -ngl 99
spore seed-cache --auto
```

## Publishing a Model (Pull Request)
1. Mint your model locally (or from Hugging Face) with your Ed25519 keypair:
   ```sh
   spore mint --from-hf <org>/<repo> --key publisher.pem \
     --torrent-url https://raw.githubusercontent.com/Ahkeylay/spore-index/main/torrents/<org>/<repo>.torrent
   ```
   Or on Windows use `scripts/mint-to-index.ps1` from the `spore` repo.
2. Place `<repo>.manifest.json` under `manifests/<org>/`, `<repo>.torrent` under `torrents/<org>/`, and add `"manifests/<org>/<repo>.manifest.json"` to `index.json`.
3. Open a PR—clients verify Ed25519 signatures, TOFU publisher keys, torrent infohashes, and per-file SHA-256 hashes automatically.
