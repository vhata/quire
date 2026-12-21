# Source once, then register the journals to show in display order.
_QUIRE_PROMPT_DIR=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P) || return 1

_quire_prompt_read() {
    local root mode label tasks inbox badge expires parts stale
    [[ -f $1 && -r $1 ]] || return 0

    # Only Bash builtins here. Treat cache contents as data, never shell code.
    while IFS=$'\t' read -r root mode label tasks inbox badge expires; do
        [[ $label =~ ^[a-z][a-z0-9]*$ && $tasks =~ ^([0-9]+|[?])$ &&
           $inbox =~ ^([0-9]+|[?])$ && $badge =~ ^(-|[ati]([?]|[0-9]+[~]?))$ &&
           $expires =~ ^[0-9]{1,12}$ ]] || continue
        stale=
        if (( EPOCHSECONDS > 10#$expires )); then stale=' ~'; fi
        case $mode in
            always) ;;
            local) [[ $PWD == "$root" || $PWD == "$root/"* ]] || continue ;;
            attention) [[ $inbox != 0 || $badge != - || $tasks == '?' || $stale ]] || continue ;;
            *) continue ;;
        esac
        parts="$label $tasks"
        if [[ $badge != - ]]; then parts+=" $badge"; fi
        if [[ $inbox != 0 ]]; then parts+=" inbox:$inbox"; fi
        QUIRE_PROMPT+="[$parts$stale] "
    done < "$1"
    return 0
}

quire_prompt_update() {
    local dir
    QUIRE_PROMPT=
    for dir in "${_QUIRE_PROMPT_DIRS[@]}"; do
        _quire_prompt_read "$dir/.cache/quire/counts"
    done
}

quire_prompt_enable() {
    local root dir hook registered='' hooked=''
    if [[ -z ${1-} || ${1-} == - ]] || (( $# > 2 )) || [[ $# == 2 && ${2-} != --watch ]]; then
        echo 'usage: quire_prompt_enable DIRECTORY [--watch]' >&2
        return 2
    fi
    root=$(CDPATH='' cd -L -- "$1" && pwd -L) || return 1
    if [[ ! -f $root/quire.toml || ! -r $root/quire.toml ]]; then
        printf 'Cannot read %s/quire.toml\n' "$root" >&2
        return 1
    fi
    if [[ ${2-} == --watch ]]; then
        # The worker takes a per-journal lock. Other shells can safely try too.
        if [[ ! -x $HOME/.venv/default/bin/python ]] || ! command -v setsid >/dev/null; then
            echo 'quire_prompt_enable --watch needs setsid and ~/.venv/default/bin/python' >&2
            return 1
        fi
        setsid -f "$HOME/.venv/default/bin/python" "$_QUIRE_PROMPT_DIR/refresh.py" "$root" \
            --watch --shell-pid "$BASHPID" \
            </dev/null >/dev/null 2>&1 || return 1
    fi
    for dir in "${_QUIRE_PROMPT_DIRS[@]}"; do
        if [[ $dir -ef $root ]]; then registered=1; fi
    done
    if [[ ! $registered ]]; then _QUIRE_PROMPT_DIRS+=("$root"); fi
    for hook in "${PROMPT_COMMAND[@]}"; do
        if [[ $hook == quire_prompt_update ]]; then hooked=1; fi
    done
    if [[ ! $hooked ]]; then PROMPT_COMMAND+=(quire_prompt_update); fi
    # Defer expansion until Bash draws the prompt.
    # shellcheck disable=SC2016
    if [[ ${PS1-} != *'${QUIRE_PROMPT}'* ]]; then PS1='${QUIRE_PROMPT}'"${PS1-}"; fi
    quire_prompt_update
}
