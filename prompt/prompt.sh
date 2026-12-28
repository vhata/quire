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
    _QUIRE_BADGE_WIDTH=$(( ${_QUIRE_BADGE_WIDTH:-0} + ${#1} + 1 ))
    if [[ $2 ]]; then
        QUIRE_PROMPT+=$'\001\e['"$2"$'m\002'"$1"$'\001\e[0m\002 '
    else
        QUIRE_PROMPT+="$1 "
    fi
}

# Print the cache directory of the journal whose resolved path is $1. It is
# outside the journal, where nothing a journal holds can supply the file the
# prompt reads: under XDG_CACHE_HOME, or HOME/.cache when that is unset,
# empty or relative, in a directory named by the SHA-256 of the path. One
# digest is a safe name for a path of any length and content. cache_dir in
# refresh.py names the same directory. Change the two together.
_quire_prompt_cache() {
    local base=${XDG_CACHE_HOME-} digest
    if [[ $base != /* ]]; then
        if [[ ${HOME-} != /* ]]; then
            echo 'No place for the prompt cache: set HOME or XDG_CACHE_HOME to an absolute path.' >&2
            return 1
        fi
        base=$HOME/.cache
    fi
    # builtin and command skip functions of the same names. GNU and BSD
    # both print the digest first. shasum is tried when sha256sum is
    # missing, fails or prints anything else.
    digest=$(builtin printf %s "$1" | command sha256sum 2>/dev/null)
    digest=${digest%% *}
    if [[ ${#digest} != 64 || $digest == *[!0123456789abcdef]* ]]; then
        digest=$(builtin printf %s "$1" | command shasum -a 256 2>/dev/null)
        digest=${digest%% *}
    fi
    if [[ ${#digest} != 64 || $digest == *[!0123456789abcdef]* ]]; then
        echo 'Naming the prompt cache needs sha256sum or shasum.' >&2
        return 1
    fi
    builtin printf '%s\n' "$base/quire/$digest"
}

# Set REPLY to directory $2 as an absolute path, the way `cd $1` names it.
# -L keeps symlinks and takes each `..` off the name, as the worker does
# with the directory it is given. -P resolves symlinks. Registration and
# quire_prompt_cache apply -L and then -P, so they name one cache. The x
# keeps a newline that ends the name, which $(...) would drop.
# On macOS -P also gives each name as it is stored on disk. A volume there
# usually ignores case, so `Garden` and `garden` are one directory, and the
# builtin would keep whichever was typed. /bin/pwd asks the kernel, as
# `resolved` in refresh.py does with F_GETPATH. Change the two together.
# `command` skips a function of that name, which Bash lets a shell define.
# This runs one command, so call it at registration and never from the hook.
_quire_prompt_path() {
    if [[ $1 == -P && $OSTYPE == darwin* ]]; then
        REPLY=$(CDPATH='' builtin cd -P -- "$2" >/dev/null && { command /bin/pwd -P 2>/dev/null || builtin pwd -P; } &&
                builtin printf x) || return 1
    else
        REPLY=$(CDPATH='' builtin cd "$1" -- "$2" >/dev/null && builtin pwd "$1" && builtin printf x) || return 1
    fi
    REPLY=${REPLY%$'\nx'}
}

# Print where the worker keeps the counts, log and stop file for a journal.
quire_prompt_cache() {
    local REPLY
    if [[ $# != 1 || -z $1 || $1 == - ]]; then
        echo 'usage: quire_prompt_cache DIRECTORY' >&2
        return 2
    fi
    _quire_prompt_path -L "$1" && _quire_prompt_path -P "$REPLY" || return 1
    _quire_prompt_cache "$REPLY"
}

# A list of name:count pairs, separated by single spaces. Check ranges in
# the C locale and insist on lowercase even if the shell sets nocasematch.
# The worker omits fresh zeroes, but a last known zero can still be stale.
_quire_prompt_valid_checks() {
    local LC_ALL=C
    [[ "$1 " =~ ^([a-z][a-z0-9_-]{0,31}:([?]|[1-9][0-9]{0,8}[~]?|0[~])\ )+$ ]] &&
        builtin test "$1" = "${1,,}"
}

# Field 13 refines the counts in field 12, in the same order. Accept it
# only as a whole. In particular a damaged field cannot turn a failure
# into a fresh count. Both lists belong to _quire_collect_checks.
_quire_check_metadata() {
    local LC_ALL=C i value alias
    local -A aliases=()
    [[ $1 == 'v1 '* && $1 != *'  '* && $1 != *' ' ]] &&
        builtin test "$1" = "${1,,}" || return 1
    IFS=' ' read -r -a presentation <<< "${1#v1 }"
    (( ${#presentation[@]} == ${#original[@]} )) || return 1
    for i in "${!presentation[@]}"; do
        [[ ${presentation[i]} =~ ^[a-z][a-z0-9_-]{0,31}:[iwc]:([?!]|[1-9][0-9]{0,8}[~!]?|0[~!])$ ]] || return 1
        alias=${presentation[i]%%:*}
        [[ $alias != inbox && ! ${aliases[$alias]-} ]] || return 1
        aliases[$alias]=1
        value=${presentation[i]##*:}
        case $value in
            '!') value='?' ;;
            *'!') value=${value%!}'~' ;;
        esac
        [[ $value == "${original[i]#*:}" ]] || return 1
    done
}

# Only visible rows participate in name collisions. Keep tokens plain
# until layout is known, so widths never include SGR or Readline bytes.
_quire_collect_checks() {
    local LC_ALL=C i word name level value
    local -a original presentation
    IFS=' ' read -r -a original <<< "$2"
    # Even a hand-written cache cannot multiply a long badge label by
    # more than the worker's limit of 16 checks per badge.
    (( ${#original[@]} <= 16 )) || return 0
    if ! _quire_check_metadata "$3"; then
        presentation=()
    fi
    for i in "${!original[@]}"; do
        word=${presentation[i]-}
        if [[ $word ]]; then
            name=${word%%:*}
            level=${word#*:}
            level=${level%%:*}
            value=${word##*:}
        else
            name=${original[i]%%:*}
            level=w
            value=${original[i]#*:}
        fi
        case $value in
            *'!') level=c ;;
            '?') level=w ;;
            *)  if [[ $4 && $value != *'~' ]]; then value+='~'; fi
                if [[ $value == *'~' && $level == i ]]; then level=w; fi ;;
        esac
        if [[ ${seen[$name]-} ]]; then seen[$name]=many; else seen[$name]=one; fi
        owners+=("$1")
        _QUIRE_CHECK_WORDS+=("$name:$value")
        _QUIRE_CHECK_LEVELS+=("$level")
    done
}

_quire_valid_palette() {
    [[ $1 == [0123456789]* && $2 == [0123456789]* && $3 == [0123456789]* &&
       "$1$2$3" != *[!0123456789\;]* && ${#1} -le 16 && ${#2} -le 16 && ${#3} -le 16 ]]
}

_quire_append_check() {
    case $2 in
        i) set -- "$1" "$3" ;;
        w) set -- "$1" "$4" ;;
        c) set -- "$1" "$5" ;;
        *) return 0 ;;
    esac
    if [[ $QUIRE_CHECKS_PROMPT ]]; then QUIRE_CHECKS_PROMPT+=' '; fi
    if [[ $2 ]]; then
        QUIRE_CHECKS_PROMPT+=$'\001\e['"$2"$'m\002'"$1"$'\001\e[0m\002'
    else
        QUIRE_CHECKS_PROMPT+="$1"
    fi
}

# With no argument draw every token. Otherwise $1 is the number of
# columns left, including the gap and excluding the terminal's last cell.
_quire_draw_checks() {
    local room=${1-} i level omitted=0 used=0 extra padding
    local -a keep=()
    QUIRE_CHECKS_PROMPT=
    (( ${#_QUIRE_CHECK_WORDS[@]} )) || return 0
    if [[ $room ]] && (( _QUIRE_CHECK_WIDTH + 2 > room )); then
        omitted=${#_QUIRE_CHECK_WORDS[@]}
        (( 3 + ${#omitted} <= room )) || return 0
        # Reserve +N and its separator. Pick by urgency, draw in the
        # original order. A shorter token can still fit after a long one.
        for level in c w i; do
            for i in "${!_QUIRE_CHECK_WORDS[@]}"; do
                [[ ${_QUIRE_CHECK_LEVELS[i]} == "$level" ]] || continue
                extra=$((omitted - 1))
                if (( used + ${#_QUIRE_CHECK_WORDS[i]} + 1 + 3 + ${#extra} <= room )); then
                    keep[i]=1
                    used=$((used + ${#_QUIRE_CHECK_WORDS[i]} + 1))
                    omitted=$extra
                fi
            done
        done
        used=$((used + 1 + ${#omitted}))
    else
        used=$_QUIRE_CHECK_WIDTH
    fi

    # The three SGR codes are shell settings, never cache data.
    set -- '' '' ''
    case ${QUIRE_CHECKS_COLOR-} in
        1) set -- 36 33 '1;31' ;;
        *:*:*)
            set -- "${QUIRE_CHECKS_COLOR%%:*}" "${QUIRE_CHECKS_COLOR#*:}"
            set -- "$1" "${2%%:*}" "${2#*:}"
            _quire_valid_palette "$@" || set -- '' '' '' ;;
    esac
    level=i
    for i in "${!_QUIRE_CHECK_WORDS[@]}"; do
        if (( omitted )) && [[ ! ${keep[i]-} ]]; then
            case ${_QUIRE_CHECK_LEVELS[i]} in
                c) level=c ;;
                w) if [[ $level == i ]]; then level=w; fi ;;
            esac
            continue
        fi
        _quire_append_check "${_QUIRE_CHECK_WORDS[i]}" "${_QUIRE_CHECK_LEVELS[i]}" "$@"
    done
    if (( omitted )); then _quire_append_check "+$omitted" "$level" "$@"; fi
    if [[ $room ]]; then
        builtin printf -v padding '%*s' "$((room - used))" ''
        QUIRE_CHECKS_PROMPT=$padding$QUIRE_CHECKS_PROMPT
    fi
}

# Call after quire_prompt_update with the visible column count of the
# user's prefix. No prompt evaluation or terminal queries here.
quire_checks_right() {
    QUIRE_CHECKS_PROMPT=
    [[ ${QUIRE_PROMPT_CHECKS-} == separate && ${_QUIRE_CHECK_WIDTH:-0} != 0 ]] || return 0
    [[ $# == 1 && ${1-} && ${COLUMNS-} && $1 != *[!0123456789]* && $COLUMNS != *[!0123456789]* &&
       ${#1} -le 6 && ${#COLUMNS} -le 5 ]] || return 0
    _quire_draw_checks "$((10#$COLUMNS - 1 - 10#$1 - _QUIRE_BADGE_WIDTH))"
}

_quire_prompt_read() {
    local root mode label tasks inbox badge expires committed dirty physical checks periodic metadata later
    local parts stale marks days named rows=0
    # $2 is the resolved form of the registered directory, or empty. $3 to $5
    # are the colour codes for a quiet badge, one to act on and one that
    # cannot be trusted, already checked by the caller, or empty for no colour.
    # $6 is the registered directory.
    local here=${6-} real=${2-}
    # The worker keeps this file in a directory it made for this user alone,
    # inside Quire's own. Show nothing when the file or either directory
    # belongs to someone else or is a symlink.
    [[ -f $1 && -r $1 && -O $1 && ! -L $1 && -O ${1%/*} && ! -L ${1%/*} &&
       -O ${1%/*/*} && ! -L ${1%/*/*} ]] || return 0

    # Only Bash builtins here. Treat cache contents as data, never shell code.
    # Bound the work per prompt: at most 64 lines of fewer than 8192 characters
    # from each file. A final line without a newline is never rendered.
    while (( rows++ < 64 )) &&
            IFS=$'\t' read -r -n 8192 root mode label tasks inbox badge expires committed dirty \
                physical checks periodic metadata later; do
        # A read that hit the limit stopped inside a line, so what follows is
        # not the start of a row. The eight separators are not in the fields,
        # nor is the one before each of the last five. Only lengths are added
        # up here. No field's text reaches arithmetic.
        if (( ${#root} + ${#mode} + ${#label} + ${#tasks} + ${#inbox} + ${#badge} +
              ${#expires} + ${#committed} + ${#dirty} +
              ${#physical} + (${#physical} > 0) + ${#checks} + (${#checks} > 0) +
              ${#periodic} + (${#periodic} > 0) + ${#metadata} + (${#metadata} > 0) +
              ${#later} + (${#later} > 0) >= 8184 )); then
            break
        fi
        # The tenth field is absent or an absolute path. The eleventh is `1`
        # when commits in the journal are not checked, and any other value
        # means no mark. The twelfth holds periodic check counts. The
        # thirteenth optionally describes their presentation. Ignore later fields.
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
        if [[ $periodic ]] && ! _quire_prompt_valid_checks "$periodic"; then periodic=; fi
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
            attention) ;;
            *) continue ;;
        esac
        if [[ $periodic && ${QUIRE_PROMPT_CHECKS-} == separate ]]; then
            _quire_collect_checks "$label" "$periodic" "$metadata" "$stale"
            periodic=
        fi
        if [[ $mode == attention ]]; then
            [[ $inbox != 0 || $badge != - || $tasks == '?' || $marks ||
               $checks || $periodic || $stale ]] || continue
        fi
        parts="$label $tasks"
        if [[ $badge != - ]]; then parts+=" $badge"; fi
        if [[ $periodic ]]; then parts+=" $periodic"; fi
        if [[ $marks ]]; then parts+=" $marks"; fi
        if [[ $checks ]]; then parts+=' unchecked'; fi
        if [[ $inbox != 0 ]]; then parts+=" inbox:$inbox"; fi
        # Colour by what the badge says. Counts that cannot be trusted and
        # commits that are not checked come first, then anything to act on.
        # The chosen code is handed on as an argument and held in no
        # variable, for the reason given in the hook.
        if [[ $stale || $checks || $tasks == '?' || $inbox == '?' || $badge == *[?~] || $periodic == *[?~]* ]]; then
            _quire_prompt_badge "[$parts$stale]" "${5-}"
        elif [[ $inbox != 0 || $badge != - || $marks || $periodic ]]; then
            _quire_prompt_badge "[$parts$stale]" "${4-}"
        else
            _quire_prompt_badge "[$parts$stale]" "${3-}"
        fi
    done < "$1"
    return 0
}

quire_prompt_update() {
    local index
    QUIRE_CHECKS_PROMPT=
    _QUIRE_BADGE_WIDTH=0
    _QUIRE_CHECK_WIDTH=0
    if [[ ${QUIRE_PROMPT_CHECKS-} == separate ]]; then
        local -a owners=()
        local -A seen=()
        _QUIRE_CHECK_WORDS=()
        _QUIRE_CHECK_LEVELS=()
    fi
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
            _quire_valid_palette "$@" || set -- '' '' '' ;;
    esac
    QUIRE_PROMPT=
    for index in "${!_QUIRE_PROMPT_DIRS[@]}"; do
        # A journal registered by an earlier prompt.sh has no cache directory
        # here until it is registered again.
        [[ ${_QUIRE_PROMPT_CACHE[index]-} ]] || continue
        _quire_prompt_read "${_QUIRE_PROMPT_CACHE[index]}/counts" "${_QUIRE_PROMPT_REAL[index]-}" "$@" \
            "${_QUIRE_PROMPT_DIRS[index]}"
    done
    if [[ ${QUIRE_PROMPT_CHECKS-} == separate ]] && (( ${#_QUIRE_CHECK_WORDS[@]} )); then
        local name
        for index in "${!_QUIRE_CHECK_WORDS[@]}"; do
            name=${_QUIRE_CHECK_WORDS[index]%%:*}
            if [[ ${seen[$name]} == many ]]; then
                _QUIRE_CHECK_WORDS[index]="${owners[index]}.${_QUIRE_CHECK_WORDS[index]}"
            fi
            _QUIRE_CHECK_WIDTH=$((_QUIRE_CHECK_WIDTH + ${#_QUIRE_CHECK_WORDS[index]} + (index > 0)))
        done
        _quire_draw_checks
    fi
    # A hook that ran before this one may have assigned PS1 afresh. Leave PS1
    # alone when it already places the badges. Single quotes defer expansion
    # until Bash draws the prompt.
    # shellcheck disable=SC2016
    if [[ ${PS1-} != *'${QUIRE_PROMPT}'* && ${PS1-} != *'$QUIRE_PROMPT'* ]]; then
        PS1='${QUIRE_PROMPT}'"${PS1-}"
    fi
}

# A snapshot across shells, independent of this shell's registrations.
quire_watchers() {
    if (( $# )); then
        echo 'usage: quire_watchers' >&2
        return 2
    fi
    if [[ ! -x ${HOME-}/.venv/default/bin/python ]]; then
        echo 'Listing watchers needs ~/.venv/default/bin/python' >&2
        return 1
    fi
    "$HOME/.venv/default/bin/python" "$_QUIRE_PROMPT_DIR/refresh.py" --watchers
}

quire_prompt_enable() {
    local root dir hook index physical cache REPLY registered='' hooked=''
    if [[ -z ${1-} || ${1-} == - ]] || (( $# > 2 )) || [[ $# == 2 && $2 != --watch && $2 != --diagnose ]]; then
        echo 'usage: quire_prompt_enable DIRECTORY [--watch|--diagnose]' >&2
        return 2
    fi
    _quire_prompt_path -L "$1" || return 1
    root=$REPLY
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
    fi
    # Resolve the directory and name its cache once, here, where a subshell
    # and a command are allowed. The hook may use neither. A shell that
    # cannot name the cache starts no worker.
    _quire_prompt_path -P "$root" || return 1
    physical=$REPLY
    cache=$(_quire_prompt_cache "$physical") || return 1
    if (( $# == 2 )); then
        # The worker checks its cache, then detaches itself and lets this
        # command return. An unusable cache is reported here on stderr.
        "$HOME/.venv/default/bin/python" "$_QUIRE_PROMPT_DIR/refresh.py" "$root" \
            --watch --detach --shell-pid "$BASHPID" </dev/null >/dev/null || return 1
    fi
    for dir in "${_QUIRE_PROMPT_DIRS[@]}"; do
        if [[ $dir -ef $root ]]; then registered=1; fi
    done
    if [[ ! $registered ]]; then _QUIRE_PROMPT_DIRS+=("$root"); fi
    # The three arrays share indexes, which Bash supplies, so no path is a
    # subscript.
    for index in "${!_QUIRE_PROMPT_DIRS[@]}"; do
        if [[ ${_QUIRE_PROMPT_DIRS[index]} -ef $root ]]; then
            _QUIRE_PROMPT_REAL[index]=$physical
            _QUIRE_PROMPT_CACHE[index]=$cache
        fi
    done
    for hook in "${PROMPT_COMMAND[@]}"; do
        if [[ $hook == quire_prompt_update ]]; then hooked=1; fi
    done
    if [[ ! $hooked ]]; then PROMPT_COMMAND+=(quire_prompt_update); fi
    # The hook also puts the badges into PS1 and keeps them there.
    quire_prompt_update
}
