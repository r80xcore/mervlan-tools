#!/bin/sh
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
HAS_REPO=0
REPO_VAL=
HAS_PROFILE=0
PROFILE_VAL=
COUNT=$#
while [ "$COUNT" -gt 0 ]; do
  arg=$1
  shift
  COUNT=$((COUNT - 1))
  case "$arg" in
    --repo)
      if [ "$COUNT" -gt 0 ]; then
        HAS_REPO=1; REPO_VAL=$1; shift; COUNT=$((COUNT - 1))
      else
        set -- "$@" "$arg"
      fi
      ;;
    --repo=*)
      HAS_REPO=1; REPO_VAL=${arg#--repo=}
      ;;
    --profile)
      if [ "$COUNT" -gt 0 ]; then
        HAS_PROFILE=1; PROFILE_VAL=$1; shift; COUNT=$((COUNT - 1))
      else
        set -- "$@" "$arg"
      fi
      ;;
    --profile=*)
      HAS_PROFILE=1; PROFILE_VAL=${arg#--profile=}
      ;;
    *)
      set -- "$@" "$arg"
      ;;
  esac
done
if [ "$HAS_REPO" -eq 1 ] && [ "$HAS_PROFILE" -eq 1 ]; then
  exec sh "$ROOT/tools.sh" --repo "$REPO_VAL" --profile "$PROFILE_VAL" gui "$@"
elif [ "$HAS_REPO" -eq 1 ]; then
  exec sh "$ROOT/tools.sh" --repo "$REPO_VAL" gui "$@"
elif [ "$HAS_PROFILE" -eq 1 ]; then
  exec sh "$ROOT/tools.sh" --profile "$PROFILE_VAL" gui "$@"
else
  exec sh "$ROOT/tools.sh" gui "$@"
fi
