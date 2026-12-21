# Source once in Bash. Add trusted journal directories with quire_add.
_QUIRE_HOME=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P) || return 1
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
    root=$(CDPATH='' cd -L -- "$1" && pwd -L) || return 1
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
    if [[ $prompt == --watch ]]; then
        quire_prompt_enable "$root" --watch || return 1
    elif [[ $prompt == --prompt ]]; then
        quire_prompt_enable "$root" || return 1
    fi
    _QUIRE_ROOTS[$name]=$root
    _QUIRE_AGENTS[$name]=$agent
    # Only the validated function name enters the definition. All user data,
    # including paths and command arguments, is expanded at invocation time.
    eval "function $name" '{
        QUIRE_COMMAND=${FUNCNAME[0]} QUIRE_AGENT=${_QUIRE_AGENTS[${FUNCNAME[0]}]} \
            "$_QUIRE_HOME/bin/quire" "${_QUIRE_ROOTS[${FUNCNAME[0]}]}" "$@"
    }'
}
