# Source before changing a journal. A calling Git hook may have exported
# paths to its own repository, worktree or temporary index.
variables=$(git rev-parse --local-env-vars)
while read -r name; do unset "$name"; done <<< "$variables"
if [[ ! -e .git || ! $(git rev-parse --show-toplevel) -ef . ]]; then
    echo 'Initialize Git in the journal root first.' >&2
    exit 1
fi
