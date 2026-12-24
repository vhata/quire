# Source once, then register the journals to show in display order.
# Quire needs Bash 5.1 or later. Keep this guard first, in syntax Bash 3.2
# can parse. An older shell reports errors below it and carries on regardless.
if [ "${BASH_VERSINFO[0]:-0}" -lt 5 ] ||
   { [ "${BASH_VERSINFO[0]}" -eq 5 ] && [ "${BASH_VERSINFO[1]}" -lt 1 ]; }; then
    echo "Quire needs Bash 5.1 or later. This shell is ${BASH_VERSION:-not Bash}." >&2
    return 1
fi

# Use the builtins directly. A cd or pwd function or alias may print.
_QUIRE_PROMPT_DIR=$(CDPATH='' builtin cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null && builtin pwd -P) || return 1

# Add one badge, $1, to QUIRE_PROMPT in the colour whose code is $2, or
# plain when $2 is empty. \001 and \002 tell Readline that the bytes between
# them take no room on the line.
_quire_prompt_badge() {
    if [[ $2 ]]; then
        QUIRE_PROMPT+=$'\001\e['"$2"$'m\002'"$1"$'\001\e[0m\002 '
    else
        QUIRE_PROMPT+="$1 "
    fi
}

_quire_prompt_read() {
    local root mode label tasks inbox badge expires committed dirty physical checks later
    local parts stale marks days named rows=0
    # $2 is the resolved form of the registered directory, or empty. $3 to $5
    # are the colour codes for a quiet badge, one to act on and one that
    # cannot be trusted, already checked by the caller, or empty for no colour.
    local here=${1%/.cache/quire/counts} real=${2-}
    [[ -f $1 && -r $1 ]] || return 0

    # Only Bash builtins here. Treat cache contents as data, never shell code.
    # Bound the work per prompt: at most 64 lines of fewer than 8192 characters
    # from each file. A final line without a newline is never rendered.
    while (( rows++ < 64 )) &&
            IFS=$'\t' read -r -n 8192 root mode label tasks inbox badge expires committed dirty physical checks later; do
        # A read that hit the limit stopped inside a line, so what follows is
        # not the start of a row. The eight separators are not in the fields,
        # nor is the one before each of the last three. Only lengths are added
        # up here. No field's text reaches arithmetic.
        if (( ${#root} + ${#mode} + ${#label} + ${#tasks} + ${#inbox} + ${#badge} +
              ${#expires} + ${#committed} + ${#dirty} +
              ${#physical} + (${#physical} > 0) + ${#checks} + (${#checks} > 0) +
              ${#later} + (${#later} > 0) >= 8184 )); then
            break
        fi
        # The tenth field is absent or an absolute path. The eleventh is `1`
        # when commits in the journal are not checked, and any other value
        # means no mark. `later` holds any fields after it and is never used,
        # so a newer cache still renders.
        [[ $label =~ ^[a-z][a-z0-9]*$ && $tasks =~ ^([0-9]+|[?])$ &&
           $inbox =~ ^([0-9]+|[?])$ && $badge =~ ^(-|[ati]([?]|[0-9]+[~]?))$ &&
           $expires =~ ^[0-9]{1,12}$ && ( -z $physical || $physical == /* ) ]] || continue
        # Git marks need both fields. Anything else, including the `-` and `0`
        # of disabled marks and the absent fields of old caches, shows none.
        marks=
        if [[ $committed =~ ^[0-9]{1,12}$ && $dirty =~ ^[01]$ ]]; then
            days=$(( (EPOCHSECONDS - 10#$committed) / 86400 ))
            if (( days > 0 )); then marks="${days}d"; fi
            if [[ $dirty == 1 ]]; then marks+='!'; fi
        fi
        if [[ $checks != 1 ]]; then checks=; fi
        stale=
        if (( EPOCHSECONDS > 10#$expires )); then stale=' ~'; fi
        case $mode in
            always) ;;
            local)
                # Bash cannot resolve $PWD here without a subshell, so compare
                # it as text with each name known for the directory: the
                # configured path, its resolved path, and the same directory
                # under the name this shell registered. Quoting keeps every
                # path a literal string, never a pattern.
                physical=${physical:-$root}
                named=
                if [[ $real && ( $physical == "$real" || $physical == "$real/"* ) ]]; then
                    named=$here${physical#"$real"}
                fi
                [[ $PWD == "$root" || $PWD == "$root/"* ||
                   $PWD == "$physical" || $PWD == "$physical/"* ||
                   ( $named && ( $PWD == "$named" || $PWD == "$named/"* ) ) ]] || continue ;;
            attention) [[ $inbox != 0 || $badge != - || $tasks == '?' || $marks || $checks || $stale ]] || continue ;;
            *) continue ;;
        esac
        parts="$label $tasks"
        if [[ $badge != - ]]; then parts+=" $badge"; fi
        if [[ $marks ]]; then parts+=" $marks"; fi
        if [[ $checks ]]; then parts+=' unchecked'; fi
        if [[ $inbox != 0 ]]; then parts+=" inbox:$inbox"; fi
        # Colour by what the badge says. Counts that cannot be trusted and
        # commits that are not checked come first, then anything to act on.
        # The chosen code is handed on as an argument and held in no
        # variable, for the reason given in the hook.
        if [[ $stale || $checks || $tasks == '?' || $inbox == '?' || $badge == *[?~] ]]; then
            _quire_prompt_badge "[$parts$stale]" "${5-}"
        elif [[ $inbox != 0 || $badge != - || $marks ]]; then
            _quire_prompt_badge "[$parts$stale]" "${4-}"
        else
            _quire_prompt_badge "[$parts$stale]" "${3-}"
        fi
    done < "$1"
    return 0
}

quire_prompt_update() {
    local index
    # QUIRE_PROMPT_COLOR=1 turns colour on. Three codes separated by colons
    # choose the colours for a quiet badge, one to act on and one that cannot
    # be trusted. Each starts with a digit and holds at most 16 digits and
    # semicolons, and nothing else reaches the escape sequence.
    # The codes are kept in this function's own arguments and nowhere else.
    # A variable would need `local`, which fails when the shell holds a
    # readonly variable of the same name and would then let that variable's
    # value through. The digits are listed because a range can match other
    # characters in some locales.
    set -- '' '' ''
    case ${QUIRE_PROMPT_COLOR-} in
        1) set -- 2 33 31 ;;
        *:*:*)
            set -- "${QUIRE_PROMPT_COLOR%%:*}" "${QUIRE_PROMPT_COLOR#*:}"
            set -- "$1" "${2%%:*}" "${2#*:}"
            if [[ $1 != [0123456789]* || $2 != [0123456789]* || $3 != [0123456789]* ||
                  "$1$2$3" == *[!0123456789\;]* || ${#1} -gt 16 || ${#2} -gt 16 || ${#3} -gt 16 ]]; then
                set -- '' '' ''
            fi ;;
    esac
    QUIRE_PROMPT=
    for index in "${!_QUIRE_PROMPT_DIRS[@]}"; do
        _quire_prompt_read "${_QUIRE_PROMPT_DIRS[index]}/.cache/quire/counts" "${_QUIRE_PROMPT_REAL[index]-}" "$@"
    done
    # A hook that ran before this one may have assigned PS1 afresh. Leave PS1
    # alone when it already places the badges. Single quotes defer expansion
    # until Bash draws the prompt.
    # shellcheck disable=SC2016
    if [[ ${PS1-} != *'${QUIRE_PROMPT}'* && ${PS1-} != *'$QUIRE_PROMPT'* ]]; then
        PS1='${QUIRE_PROMPT}'"${PS1-}"
    fi
}

quire_prompt_enable() {
    local root dir hook registered='' hooked=''
    if [[ -z ${1-} || ${1-} == - ]] || (( $# > 2 )) || [[ $# == 2 && $2 != --watch && $2 != --diagnose ]]; then
        echo 'usage: quire_prompt_enable DIRECTORY [--watch|--diagnose]' >&2
        return 2
    fi
    root=$(CDPATH='' builtin cd -L -- "$1" >/dev/null && builtin pwd -L) || return 1
    if [[ ! -f $root/quire.toml || ! -r $root/quire.toml ]]; then
        printf 'Cannot read %s/quire.toml\n' "$root" >&2
        return 1
    fi
    if (( $# == 2 )); then
        # The worker takes a per-journal lock. Other shells can safely try too.
        if [[ ! -x $HOME/.venv/default/bin/python ]]; then
            echo 'Watcher startup needs ~/.venv/default/bin/python' >&2
            return 1
        fi
        if [[ $2 == --diagnose ]]; then
            # Run the same interpreter in the foreground to report startup errors.
            "$HOME/.venv/default/bin/python" "$_QUIRE_PROMPT_DIR/refresh.py" "$root" --diagnose
            return
        fi
        # The worker checks its cache, then detaches itself and lets this
        # command return. An unusable cache is reported here on stderr.
        "$HOME/.venv/default/bin/python" "$_QUIRE_PROMPT_DIR/refresh.py" "$root" \
            --watch --detach --shell-pid "$BASHPID" </dev/null >/dev/null || return 1
    fi
    for dir in "${_QUIRE_PROMPT_DIRS[@]}"; do
        if [[ $dir -ef $root ]]; then registered=1; fi
    done
    if [[ ! $registered ]]; then _QUIRE_PROMPT_DIRS+=("$root"); fi
    # Resolve the directory once, here, where a subshell is allowed. The two
    # arrays share indexes, which Bash supplies, so no path is a subscript.
    local index physical
    physical=$(CDPATH='' builtin cd -P -- "$root" >/dev/null && builtin pwd -P) || physical=
    for index in "${!_QUIRE_PROMPT_DIRS[@]}"; do
        if [[ ${_QUIRE_PROMPT_DIRS[index]} -ef $root ]]; then _QUIRE_PROMPT_REAL[index]=$physical; fi
    done
    for hook in "${PROMPT_COMMAND[@]}"; do
        if [[ $hook == quire_prompt_update ]]; then hooked=1; fi
    done
    if [[ ! $hooked ]]; then PROMPT_COMMAND+=(quire_prompt_update); fi
    # The hook also puts the badges into PS1 and keeps them there.
    quire_prompt_update
}
