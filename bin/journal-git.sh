# Source before changing a journal. A calling Git hook may have exported
# paths to its own repository, worktree or temporary index.
variables=$(git rev-parse --local-env-vars)
while read -r name; do unset "$name"; done <<< "$variables"
# Git ends its answer with one newline. Any before it belong to the path,
# and a command substitution would drop those too, so the answer is read
# whole and loses only that one.
toplevel=''
if [[ -e .git ]]; then
    IFS= read -r -d '' toplevel < <(git rev-parse --show-toplevel) || true
fi
if [[ $toplevel != *$'\n' || ! ${toplevel%$'\n'} -ef . ]]; then
    echo 'Initialize Git in the journal root first.' >&2
    exit 1
fi
