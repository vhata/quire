# Source before changing a journal. A calling Git hook may have exported
# paths to its own repository, worktree or temporary index.
variables=$(git rev-parse --local-env-vars)
while read -r name; do unset "$name"; done <<< "$variables"
# Put a path that Git prints in REPLY. Git ends its answer with one
# newline. Any before it belong to the path, and a command substitution
# would drop those too, so an x after the answer keeps them and goes with
# that one newline. A Git that fails, or an answer without that newline,
# is no answer: REPLY is then empty and the status is 1.
git_path() {
    if REPLY=$(git "$@" && printf x) && [[ $REPLY == *$'\n'x ]]; then
        REPLY=${REPLY%$'\n'x}
    else
        REPLY=''
        return 1
    fi
}
if [[ ! -e .git ]] || ! git_path rev-parse --show-toplevel || [[ ! $REPLY -ef . ]]; then
    echo 'Initialize Git in the journal root first.' >&2
    exit 1
fi
