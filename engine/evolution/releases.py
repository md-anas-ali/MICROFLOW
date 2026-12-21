"""Persistence in GitHub Releases (tag `engine-assets`): the memory file and a pack of the CC0 assets used so far.

Needs the `gh` CLI with GH_TOKEN and `contents: write`. Every failure is logged and ignored: it never fails a video."""
from __future__ import annotations

import hashlib
import subprocess
import tarfile
from pathlib import Path

from ..core import truthy, env, env_int, log

MEMORY, PACK = "engine-memory.json", "engine-asset-pack.tar.gz"
ASSET_TYPES = {".json", ".hdr", ".exr", ".jpg", ".jpeg", ".png", ".gltf", ".glb", ".bin", ".mp3", ".ogg", ".wav", ".flac"}


class ReleaseStore:
    def __init__(self, work: Path):
        self.tag = env("ENGINE_ASSETS_TAG", "engine-assets")
        self.repo = env("GITHUB_REPOSITORY")
        self.enabled = bool(self.repo and env("GH_TOKEN")) and env("ENGINE_EVOLVE", "1") != "0"
        self.dir = work / "release"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.restored_digest = ""

    def _gh(self, *args: str) -> bool:
        try:
            r = subprocess.run(["gh", "release", *args, "--repo", self.repo], capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as e:
            log("evolve", f"gh {args[0]}: {type(e).__name__}")
            return False
        if r.returncode != 0:
            log("evolve", f"gh release {args[0]}: {r.stderr.strip()[:160]}")
        return r.returncode == 0

    @staticmethod
    def _files(asset_dir: Path) -> list[Path]:
        return sorted(p for p in asset_dir.rglob("*") if p.is_file() and not p.is_symlink() and p.suffix.lower() in ASSET_TYPES)

    def _digest(self, asset_dir: Path) -> str:
        listing = "".join(f"{p.relative_to(asset_dir)}:{p.stat().st_size};" for p in self._files(asset_dir))
        return hashlib.sha256(listing.encode()).hexdigest()

    def restore(self, memory_path: Path, asset_dir: Path) -> None:
        if not self.enabled:
            return
        if self._gh("download", self.tag, "--pattern", MEMORY, "--dir", str(self.dir), "--clobber"):
            memory_path.parent.mkdir(parents=True, exist_ok=True)
            memory_path.write_bytes((self.dir / MEMORY).read_bytes())
        if self._gh("download", self.tag, "--pattern", PACK, "--dir", str(self.dir), "--clobber"):
            try:
                root = asset_dir.resolve()
                with tarfile.open(self.dir / PACK, "r:gz") as tar:
                    for m in tar.getmembers():
                        target = (root / m.name).resolve()
                        # only plain files of known media types, inside the asset folder; never overwrite
                        if m.isfile() and root in target.parents and target.suffix.lower() in ASSET_TYPES and not target.exists():
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(tar.extractfile(m).read())
                self.restored_digest = self._digest(asset_dir)
            except (OSError, tarfile.TarError) as e:
                log("evolve", f"asset pack unreadable ({type(e).__name__})")

    def publish(self, memory_path: Path, asset_dir: Path) -> list[str]:
        if not self.enabled or truthy("ENGINE_NO_PUBLISH"):          # dry runs / smoke tests never write to the repository's Releases
            return []
        if not self._gh("view", self.tag) and not self._gh("create", self.tag, "--title", "Engine assets", "--latest=false",
                                                           "--notes", "Learned memory and CC0 asset pack. Updated automatically."):
            return []
        uploads = [memory_path]
        files = self._files(asset_dir)
        size = sum(p.stat().st_size for p in files)
        if files and self._digest(asset_dir) != self.restored_digest:
            if size <= env_int("ENGINE_ASSET_PACK_MAX_MB", 600) * 1_000_000:
                pack = self.dir / PACK
                with tarfile.open(pack, "w:gz") as tar:
                    for p in files:
                        tar.add(p, arcname=str(p.relative_to(asset_dir)))
                uploads.append(pack)
            else:
                log("evolve", f"asset pack skipped: {size // 1_000_000} MB is over ENGINE_ASSET_PACK_MAX_MB")
        return [p.name for p in uploads if p.exists() and self._gh("upload", self.tag, str(p), "--clobber")]


def sync_brain_memory(work: Path, memory_path: Path, asset_dir: Path | None = None, *, publish: bool = False) -> dict:
    """Restore (and optionally publish) Creative Brain JSON memory via GitHub Releases with safe offline fallback."""
    store = ReleaseStore(work)
    ad = asset_dir or (work / "assets")
    ad.mkdir(parents=True, exist_ok=True)
    result = {"enabled": store.enabled, "restored": False, "published": []}
    if not store.enabled:
        return result
    try:
        store.restore(memory_path, ad)
        result["restored"] = memory_path.exists()
        if publish and memory_path.exists():
            result["published"] = store.publish(memory_path, ad)
    except Exception as e:  # noqa: BLE001 - offline safe fallback
        log("evolve", f"sync_brain_memory skipped ({type(e).__name__})")
    return result
