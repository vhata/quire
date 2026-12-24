# Source before changing a journal. A calling Git hook may have exported
# paths to its own repository, worktree or temporary index.
variables=$(git rev-parse --local-env-vars)
while read -r name; do unset "$name"; done <<< "$variables"
# Put a path that Git prints in REPLY. Git ends its answer with one
# newline. Any before it belong to the path, and a command substitution
# would drop those too, so the answer is read whole and loses only that
# one. Without that newline there is no answer, and the status is 1.
git_path() {
    REPLY=''
    IFS= read -r -d '' REPLY < <(git "$@") || true
    [[ $REPLY == *$'\n' ]] || return 1
    REPLY=${REPLY%$'\n'}
}
if [[ ! -e .git ]] || ! git_path rev-parse --show-toplevel || [[ ! $REPLY -ef . ]]; then
    echo 'Initialize Git in the journal root first.' >&2
    exit 1
fi
