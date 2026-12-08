# Drop-in art packs (e.g. Illlustrations.co)

Illlustrations.co has no scriptable, stable download URL, so it cannot be fetched automatically. To use it (Modern mode):
1. Download the free SVG pack yourself from https://illlustrations.co and read its licence.
2. Put the `.svg` files in `assets/libs/dropin/illlustrations/` and add `pack.json` next to them:
   `{"name": "Illlustrations", "author": "Vijay Verma", "license": "<what the site says>", "source": "https://illlustrations.co", "credit_required": true, "kind": "scene"}`
3. Commit. The pipeline picks them up automatically (scripts with <script>, event handlers or external images are skipped) and
   adds a credit line to the video description when `credit_required` is true.
Without a pack, Modern mode simply uses Humaaans + Lucide.
