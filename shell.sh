# Source once in Bash. Add trusted journal directories with quire_add.
# Quire needs Bash 5.1 or later. Keep this guard first, in syntax Bash 3.2
# can parse. An older shell reports errors below it and carries on regardless.
if [ "${BASH_VERSINFO[0]:-0}" -lt 5 ] ||
   { [ "${BASH_VERSINFO[0]}" -eq 5 ] && [ "${BASH_VERSINFO[1]}" -lt 1 ]; }; then
    echo "Quire needs Bash 5.1 or later. This shell is ${BASH_VERSION:-not Bash}." >&2
    return 1
fi

# Keep trailing newlines in the directory name. Split the path in Bash
# and protect the output of pwd with an x, as in quire_add below.
# Use the builtins directly. A cd or pwd function or alias may print.
_QUIRE_HOME=$(
    if [[ ${BASH_SOURCE[0]} == */* ]]; then
        CDPATH='' builtin cd -- "${BASH_SOURCE[0]%/*}/" >/dev/null || exit 1
    fi
    builtin pwd -P && builtin printf x
) || return 1
_QUIRE_HOME=${_QUIRE_HOME%$'\nx'}
source "$_QUIRE_HOME/prompt/prompt.sh" || return 1
declare -gA _QUIRE_ROOTS _QUIRE_AGENTS

_quire_usage() {
    echo 'usage: quire_add DIRECTORY [--as NAME] [--agent PROGRAM] [--prompt|--watch]' >&2
    return 2
}

quire_add() {
    if (( ! $# )); then _quire_usage; return; fi
    local root name agent=codex prompt=
    if [[ -z $1 || $1 == - || ! -d $1/projects || ! -f $1/inbox.md ]]; then
        printf 'Expected projects/ and inbox.md in %s\n' "$1" >&2
        return 1
    fi
    # A command substitution drops every newline at the end, and a directory
    # name may end in one. The x keeps them, and goes with pwd's own newline.
    root=$(CDPATH='' builtin cd -L -- "$1" >/dev/null && builtin pwd -L && builtin printf x) || return 1
    root=${root%$'\n'x}
    name=${root##*/}
    shift
    while (( $# )); do
        case $1 in
            --as|--agent)
                if [[ -z ${2-} ]]; then _quire_usage; return; fi
                if [[ $1 == --as ]]; then name=$2; else agent=$2; fi
                shift 2 ;;
            --prompt|--watch) prompt=$1; shift ;;
            *) _quire_usage; return ;;
        esac
    done
    if [[ ! $name =~ ^[a-zA-Z_][a-zA-Z_0-9]*$ ]]; then
        echo 'Choose a Bash identifier with --as NAME.' >&2
        return 2
    fi
    if [[ ${_QUIRE_ROOTS[$name]-} != "$root" ]] && type -t "$name" >/dev/null; then
        printf '%s is already in use. Choose another name with --as NAME.\n' "$name" >&2
        return 1
    fi
    _QUIRE_ROOTS[$name]=$root
    _QUIRE_AGENTS[$name]=$agent
    # Only the validated function name enters the definition. All user data,
    # including paths and command arguments, is expanded at invocation time.
    eval "function $name" '{
        QUIRE_COMMAND=${FUNCNAME[0]} QUIRE_AGENT=${_QUIRE_AGENTS[${FUNCNAME[0]}]} \
            "$_QUIRE_HOME/bin/quire" "${_QUIRE_ROOTS[${FUNCNAME[0]}]}" "$@"
    }'
    # The command exists by now, so a journal keeps it when its badge or
    # watcher cannot start. Status 3 tells that apart from a refused registration.
    if [[ $prompt == --watch ]]; then
        quire_prompt_enable "$root" --watch && return
    elif [[ $prompt == --prompt ]]; then
        quire_prompt_enable "$root" && return
    else
        return 0
    fi
    printf 'Registered %s without its prompt badge.\n' "$name" >&2
    return 3
}
