#!/usr/bin/env bash
# What the GitHub Action does.  The inputs arrive as variables, never as a part of a command.
set -uo pipefail

source="${GITHUB_ACTION_PATH}"
if [ -n "${WT_VERSION}" ]; then source="worksthere==${WT_VERSION}"; fi

arguments=("${WT_FOLDER}" --yes --plain --markdown "${GITHUB_STEP_SUMMARY}")
while IFS= read -r line; do
  if [ -n "${line//[[:space:]]/}" ]; then arguments+=(--run "${line}"); fi
done <<< "${WT_RUN}"
read -r -a more <<< "${WT_OPTIONS}"

uv tool run --quiet --python 3.12 --from "${source}" worksthere "${arguments[@]}" ${more[@]+"${more[@]}"}
code=$?

case "${code}" in
  0) verdict=works ;;
  1) verdict=broken ;;
  3) verdict=unknown ;;
  *) echo "::error::worksthere could not check the project."; exit "${code}" ;;
esac
echo "verdict=${verdict}" >> "${GITHUB_OUTPUT}"

if [ "${verdict}" = unknown ] && [ "${WT_STRICT}" != true ]; then
  echo "::warning::The check could not tell whether the project works. The summary says why."
  exit 0
fi
exit "${code}"
