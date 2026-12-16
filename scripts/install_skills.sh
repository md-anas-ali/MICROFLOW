#!/usr/bin/env bash
# Claude Code skills — প্রতিটা repo আলাদা cache হয়।
#   bash install_skills.sh fetch <owner/repo>   # এক repo clone করে cache folder এ রাখে
#   bash install_skills.sh link                 # cache folder এর সব repo থেকে ~/.claude/skills এ বসায়
set -u

CACHE_DIR="${SKILL_REPO_CACHE:-$HOME/.cache/skill-repos}"
SKILLS_DIR="${CLAUDE_SKILLS_DIR:-$HOME/.claude/skills}"

put_skill() {  # $1=source dir  $2=skill name — পুরনো কপি পুরোপুরি replace করে
  rm -rf "$SKILLS_DIR/$2"
  mkdir -p "$SKILLS_DIR/$2"
  cp -a "$1/." "$SKILLS_DIR/$2/"
  echo "  ✔ $2"
}

case "${1:-}" in
  fetch)
    repo="${2:?usage: fetch owner/repo}"
    name="$(basename "$repo")"
    tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
    echo "==> fetch $repo"
    if GIT_TERMINAL_PROMPT=0 git clone --depth 1 --quiet "https://github.com/$repo.git" "$tmp/$name"; then
      rm -rf "$tmp/$name/.git" "$CACHE_DIR/$name"
      mkdir -p "$CACHE_DIR"
      mv "$tmp/$name" "$CACHE_DIR/$name"
      echo "ok=true" >> "${GITHUB_OUTPUT:-/dev/null}"
    else
      echo "  ⚠ clone failed: $repo (skipped)"
      echo "ok=false" >> "${GITHUB_OUTPUT:-/dev/null}"
    fi
    ;;
  link)
    mkdir -p "$SKILLS_DIR"
    n=0
    for repo_dir in "$CACHE_DIR"/*/; do
      [ -d "$repo_dir" ] || continue
      repo_dir="${repo_dir%/}"; name="$(basename "$repo_dir")"
      echo "==> $name"
      if [ -d "$repo_dir/skills" ] && find "$repo_dir/skills" -mindepth 2 -maxdepth 2 -name SKILL.md | grep -q .; then
        # Layout A: skills/<name>/SKILL.md
        for d in "$repo_dir"/skills/*/; do
          [ -f "$d/SKILL.md" ] || continue
          put_skill "${d%/}" "$(basename "$d")"; n=$((n + 1))
        done
      elif [ -f "$repo_dir/SKILL.md" ]; then
        # Layout B: root এ একটাই SKILL.md — পুরো repo একটা skill
        put_skill "$repo_dir" "$name"; n=$((n + 1))
      else
        echo "  ⚠ no SKILL.md in $name"
      fi
    done
    echo "Skills linked: $n  →  $SKILLS_DIR"
    ;;
  *)
    echo "usage: $0 fetch <owner/repo> | link"; exit 1 ;;
esac
exit 0
