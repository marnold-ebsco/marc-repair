#!/usr/bin/env bash
# install.sh -- fetch and set up marc_repair without cloning the full repo.
#
# Downloads only the files marc_repair.py actually needs to run (plus
# README/docs), pinned to one commit SHA, and creates a ready-to-use venv.
# Safe to re-run: with no flags it checks for a newer commit and updates
# in place (leaving the venv alone unless the interpreter choice changes
# or --recreate-venv is passed).
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/marnold-ebsco/marc-repair/main/install.sh | bash -s -- [options]
#   ./install.sh [options]
#
# Options:
#   --dir PATH           Install location (default: ./marc_repair)
#   --interpreter NAME   cpython (default) or pypy
#   --ref REF            Branch or tag to install from (default: main)
#   --recreate-venv      Delete and rebuild the venv even if one exists
#   --no-link            Don't symlink marc_repair onto PATH (see below)
#   --check              Only report whether an update is available; change nothing
#   -h, --help           Show this help

set -euo pipefail

REPO="marnold-ebsco/marc-repair"
INSTALL_DIR="./marc_repair"
INTERPRETER="cpython"
REF="main"
RECREATE_VENV=0
CHECK_ONLY=0
NO_LINK=0
DIR_EXPLICIT=0

# Files needed to run marc_repair.py, relative to repo root. Deliberately
# excludes tests/, fixtures, and generated data -- see docs/REPAIR_CATEGORIES.md
# in the repo for what those are.
FILES=(
  "marc_repair.py"
  "marc_repair_lib/__init__.py"
  "marc_repair_lib/common.py"
  "marc_repair_lib/qa.py"
  "marc_repair_lib/core.py"
  "marc_repair_lib/marc8.py"
  "marc_repair_lib/patching.py"
  "marc_repair_lib/report.py"
  "marc_repair_lib/pdf_log.py"
  "marc_repair_lib/self_update.py"
  "marc_repair_lib/switches.py"
  "marc_repair_lib/cli.py"
  "marc_repair_lib/fonts/DejaVuSans.ttf"
  "marc_repair_lib/fonts/DejaVuSans-Bold.ttf"
  "marc_repair_lib/fonts/DejaVuSansMono.ttf"
  "marc_repair_lib/fonts/DejaVuSansMono-Bold.ttf"
  "marc_repair_lib/fonts/LICENSE.txt"
  "marc_repair_lib/fonts/Unifont.ttf"
  "marc_repair_lib/fonts/Unifont-SMP.ttf"
  "marc_repair_lib/fonts/Unifont-OFL-1.1.txt"
  "marc_repair_profile.py"
  "split_merged_checkins.py"
  "profiles/mark-bib.json"
  "profiles/mark-holdings.json"
  "profiles/mark-wms.json"
  "profiles/examples/conservative.json"
  "profiles/examples/full.json"
  "profiles/examples/sierra.json"
  "pyproject.toml"
  "requirements.txt"
  "required_a_tags.txt"
  "holdings_required_a_tags.txt"
  "non_repeatable_tags.txt"
  "standard_marc_fields.txt"
  "instance_mapped_marc_fields.txt"
  "approved_language_codes.txt"
  "README.md"
  "docs/REPAIR_CATEGORIES.md"
)

VERSION_MARKER=".marc_repair_install_version"

usage() {
  sed -n '/^# Usage:/,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'
}

# `set -u` turns a missing $2 (e.g. a bare trailing "--dir") into an
# "unbound variable" crash with no context -- this checks for it up
# front so a dropped value gets a clear error instead.
need_value() {
  if [[ $# -lt 2 ]]; then
    echo "Error: $1 requires a value" >&2
    exit 1
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir) need_value "$@"; INSTALL_DIR="$2"; DIR_EXPLICIT=1; shift 2 ;;
    --interpreter) need_value "$@"; INTERPRETER="$2"; shift 2 ;;
    --ref) need_value "$@"; REF="$2"; shift 2 ;;
    --recreate-venv) RECREATE_VENV=1; shift ;;
    --no-link) NO_LINK=1; shift ;;
    --check) CHECK_ONLY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

if [[ "$INTERPRETER" != "cpython" && "$INTERPRETER" != "pypy" ]]; then
  echo "Error: --interpreter must be 'cpython' or 'pypy', got '$INTERPRETER'" >&2
  exit 1
fi

# Catch the easy-to-make mistake of running install.sh (with no --dir)
# from *inside* an existing install -- with the default "./marc_repair",
# that creates a nested marc_repair/marc_repair/ instead of updating the
# one you're standing in, and the only sign something's wrong is that
# the outer VERSION_MARKER silently never changes. Only fires when
# --dir was left at its default, since an explicit "--dir ./marc_repair"
# from here is unambiguous -- the person clearly meant to nest it.
if [[ "$DIR_EXPLICIT" -eq 0 && -f "./${VERSION_MARKER}" ]]; then
  echo "Error: the current directory already looks like a marc_repair install" >&2
  echo "(found ./${VERSION_MARKER} here). Running with no --dir would create a" >&2
  echo "nested ${INSTALL_DIR} inside it instead of updating this one in place." >&2
  echo >&2
  echo "Did you mean:" >&2
  echo "  ./install.sh --dir ." >&2
  echo >&2
  echo "Or, if you really do want a nested install here, pass --dir explicitly:" >&2
  echo "  ./install.sh --dir ${INSTALL_DIR}" >&2
  exit 1
fi

need() {
  command -v "$1" >/dev/null 2>&1 || { echo "Error: '$1' is required but not found on PATH." >&2; exit 1; }
}
need curl
need python3

# Prints "<sha> <committer date>" for REF (the date goes into the install info
# file below, so a run's log can say when its commit was made).
resolve_commit() {
  curl -fsSL "https://api.github.com/repos/${REPO}/commits/${REF}" \
    | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['sha'], d['commit']['committer']['date'])"
}

echo "Resolving latest commit for ${REPO}@${REF}..."
COMMIT_INFO="$(resolve_commit)"
read -r REMOTE_SHA REMOTE_DATE <<< "$COMMIT_INFO"
echo "Latest commit: ${REMOTE_SHA} (committed ${REMOTE_DATE})"

# install.sh isn't in FILES below -- it can't safely rewrite itself
# mid-loop the way those files get rewritten -- so a stale local copy
# would otherwise silently keep running old install.sh logic forever,
# even once its downloaded files report "up to date". Check and
# refresh it separately, here, before anything else runs.
if [[ "$0" == *install.sh && -f "$0" ]]; then
  TMP_INSTALL_SH="$(mktemp)"
  curl -fsSL "https://raw.githubusercontent.com/${REPO}/${REMOTE_SHA}/install.sh" -o "$TMP_INSTALL_SH"
  if ! cmp -s "$TMP_INSTALL_SH" "$0"; then
    if [[ "$CHECK_ONLY" -eq 1 ]]; then
      echo "install.sh itself has an update available upstream (in addition to any shown below)."
      rm -f "$TMP_INSTALL_SH"
    else
      echo "install.sh itself changed upstream -- updating it now; re-run the same command to pick up the fix."
      cp "$TMP_INSTALL_SH" "$0"
      chmod +x "$0"
      rm -f "$TMP_INSTALL_SH"
      exit 0
    fi
  else
    rm -f "$TMP_INSTALL_SH"
  fi
fi

LOCAL_SHA=""
if [[ -f "${INSTALL_DIR}/${VERSION_MARKER}" ]]; then
  LOCAL_SHA="$(cat "${INSTALL_DIR}/${VERSION_MARKER}")"
fi

if [[ -n "$LOCAL_SHA" && "$LOCAL_SHA" == "$REMOTE_SHA" ]]; then
  echo "Already up to date (${LOCAL_SHA})."
  if [[ "$CHECK_ONLY" -eq 1 ]]; then exit 0; fi
elif [[ -n "$LOCAL_SHA" ]]; then
  echo "Update available: ${LOCAL_SHA} -> ${REMOTE_SHA}"
  if [[ "$CHECK_ONLY" -eq 1 ]]; then exit 0; fi
else
  echo "No existing install found at ${INSTALL_DIR}; installing fresh."
  if [[ "$CHECK_ONLY" -eq 1 ]]; then exit 0; fi
fi

mkdir -p "${INSTALL_DIR}/docs"

echo "Fetching files pinned to ${REMOTE_SHA}..."
for f in "${FILES[@]}"; do
  url="https://raw.githubusercontent.com/${REPO}/${REMOTE_SHA}/${f}"
  dest="${INSTALL_DIR}/${f}"
  mkdir -p "$(dirname "$dest")"
  curl -fsSL "$url" -o "$dest"
  echo "  ${f}"
done

echo "${REMOTE_SHA}" > "${INSTALL_DIR}/${VERSION_MARKER}"
# Read by marc_repair's log header ("Script version:"); the marker above stays
# SHA-only because the up-to-date check compares it to the resolved SHA.
printf 'sha=%s\ndate=%s\nref=%s\n' "${REMOTE_SHA}" "${REMOTE_DATE}" "${REF}" \
  > "${INSTALL_DIR}/.marc_repair_install_info"

VENV_DIR="${INSTALL_DIR}/venv"
INTERPRETER_MARKER="${INSTALL_DIR}/.marc_repair_interpreter"
PREV_INTERPRETER=""
[[ -f "$INTERPRETER_MARKER" ]] && PREV_INTERPRETER="$(cat "$INTERPRETER_MARKER")"

if [[ "$PREV_INTERPRETER" != "$INTERPRETER" && -n "$PREV_INTERPRETER" ]]; then
  echo "Interpreter changed (${PREV_INTERPRETER} -> ${INTERPRETER}); rebuilding venv."
  RECREATE_VENV=1
fi

if [[ "$RECREATE_VENV" -eq 0 && -f "${VENV_DIR}/pyvenv.cfg" ]]; then
  # venv/bin/python3 can be a symlink to a floating alias (e.g. mise), so
  # the venv may be stale after the alias moves to another minor version.
  BUILT_VER="$(sed -n 's/^version\(_info\)\? *= *\([0-9]*\.[0-9]*\).*/\2/p' "${VENV_DIR}/pyvenv.cfg" | head -1)"
  if [[ "$INTERPRETER" != "pypy" ]] && command -v python3 >/dev/null 2>&1; then
    NOW_VER="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
    if [[ -n "$BUILT_VER" && -n "$NOW_VER" && "$BUILT_VER" != "$NOW_VER" ]]; then
      echo "Venv was built with Python ${BUILT_VER} but python3 is now ${NOW_VER}; rebuilding venv."
      RECREATE_VENV=1
    fi
  fi
fi

if [[ "$RECREATE_VENV" -eq 1 && -d "$VENV_DIR" ]]; then
  rm -rf "$VENV_DIR"
fi

if [[ ! -d "$VENV_DIR" ]]; then
  if [[ "$INTERPRETER" == "pypy" ]]; then
    need pypy3
    echo "Creating PyPy venv at ${VENV_DIR}..."
    pypy3 -m venv "$VENV_DIR"
  else
    need python3
    echo "Creating CPython venv at ${VENV_DIR}..."
    python3 -m venv "$VENV_DIR"
  fi
else
  echo "Reusing existing venv at ${VENV_DIR}."
fi

echo "${INTERPRETER}" > "$INTERPRETER_MARKER"

echo "Installing dependencies (incl. pymarc)..."
"${VENV_DIR}/bin/pip" install --quiet --upgrade pip
"${VENV_DIR}/bin/pip" install --quiet "${INSTALL_DIR}"

# Write a marc_repair wrapper that runs marc_repair.py in place, rather
# than relying on a pip-generated entry point -- pip would copy the
# script into site-packages, away from required_a_tags.txt /
# non_repeatable_tags.txt / holdings_required_a_tags.txt, which it
# locates by path relative to itself, breaking those defaults.
ABS_INSTALL_DIR="$(cd "${INSTALL_DIR}" && pwd)"
ABS_VENV_DIR="${ABS_INSTALL_DIR}/venv"
cat > "${VENV_DIR}/bin/marc_repair" <<WRAPPER
#!/usr/bin/env bash
exec "${ABS_VENV_DIR}/bin/python3" "${ABS_INSTALL_DIR}/marc_repair.py" "\$@"
WRAPPER
chmod +x "${VENV_DIR}/bin/marc_repair"

# Same for the standalone tool that splits merged Sierra check-in records.
cat > "${VENV_DIR}/bin/split_merged_checkins" <<WRAPPER
#!/usr/bin/env bash
exec "${ABS_VENV_DIR}/bin/python3" "${ABS_INSTALL_DIR}/split_merged_checkins.py" "\$@"
WRAPPER
chmod +x "${VENV_DIR}/bin/split_merged_checkins"

# Symlink the wrapper onto PATH so it runs bare, without activating
# the venv first -- only into ~/.local/bin, and only if that's already
# on PATH, since guessing at a system-wide location (e.g.
# /usr/local/bin) could silently require sudo or fail.
LINKED_PATH=""
if [[ "$NO_LINK" -eq 0 ]]; then
  if [[ ":$PATH:" == *":$HOME/.local/bin:"* ]]; then
    mkdir -p "$HOME/.local/bin"
    ln -sf "${ABS_VENV_DIR}/bin/marc_repair" "$HOME/.local/bin/marc_repair"
    ln -sf "${ABS_VENV_DIR}/bin/split_merged_checkins" "$HOME/.local/bin/split_merged_checkins"
    LINKED_PATH="$HOME/.local/bin/marc_repair"
  fi
fi

# $0 is "bash" when run via `curl | bash -s --`, so it's not a usable
# path to re-invoke -- fall back to re-fetching via curl in that case.
case "$0" in
  *install.sh) RERUN_CMD="$0" ;;
  *) RERUN_CMD="curl -fsSL https://raw.githubusercontent.com/${REPO}/main/install.sh | bash -s --" ;;
esac

cat <<EOF

Done. marc_repair (${INTERPRETER}, commit ${REMOTE_SHA:0:12}) is ready at:
  ${INSTALL_DIR}
EOF

if [[ -n "$LINKED_PATH" ]]; then
  cat <<EOF

Linked to ${LINKED_PATH} -- just run:
  marc_repair --help
EOF
else
  cat <<EOF

Could not symlink onto PATH (~/.local/bin isn't on it, or --no-link was
passed). Activate and run:
  source "${VENV_DIR}/bin/activate"
  marc_repair --help

Or without activating:
  "${VENV_DIR}/bin/marc_repair" --help
EOF
fi

cat <<EOF

Check for updates later without changing anything:
  ${RERUN_CMD} --dir "${INSTALL_DIR}" --interpreter ${INTERPRETER} --check

Apply an update in place:
  ${RERUN_CMD} --dir "${INSTALL_DIR}" --interpreter ${INTERPRETER}
EOF
