# Drop-in art packs

## Illlustrations.co (automatic)
The pack (MIT, by Vijay Verma, repo `realvjy/illlustrations`) is downloaded for you into `assets/libs/dropin/illlustrations/`:
- by `node tools/asset_builder/fetch_illlustrations.mjs` (add `--force` to refresh),
- by `node tools/asset_builder/build.mjs` (runs it at the end),
- by the `studio-video.yml` workflow (a step before "Bangla fonts"; skipped when the files already exist).

`pack.json` (`credit_required: true`) and `LICENSE.txt` are written next to the SVGs, so the credit line is added to the video description automatically.

## Other packs
Put `.svg` files in `assets/libs/dropin/<pack>/` with a `pack.json` like `{"name","author","license","source","credit_required","kind":"scene"}`.
Files with `<script>`, event handlers or external images are skipped.
