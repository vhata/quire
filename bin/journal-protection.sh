# Source to define journal_protection. Call it from the journal root with
# inherited Git variables cleared, giving the toolkit's bin directory and the
# journal's command name. It prints what keeps commits here from being
# checked, if anything, and returns
#   0  nothing to report
#   1  protect has been run here, but a commit would not reach its checks
#   2  commits are blocked because the recorded toolkit has no hooks
#   3  protect has not been run and the configured hooks path is missing
# Git runs no hooks, and says nothing, when its hooks path is missing or
# names another directory, or when a hook is gone or not executable. This
# runs Git three times and reads the two installed hooks in the shell.
journal_protection() {
    local bin=$1 name=$2 used='' own='' toolkit expected hook protected=0
    # The directory Git will use, then the repository's own. Either path
    # may hold a newline and rev-parse has no other separator, so each
    # answer is asked for alone and read whole, less the newline Git adds.
    IFS= read -r -d '' used < <(git rev-parse --git-path hooks) || true
    IFS= read -r -d '' own < <(git rev-parse --git-common-dir) || true
    [[ $used == *$'\n' && $own == *$'\n' ]] || return 0
    used=${used%$'\n'} own=${own%$'\n'}/hooks
    if toolkit=$(git config --local --get quire.journalHooks); then protected=1; fi
    if [[ $used != "$own" && ! -d $used ]]; then
        echo 'Warning: Git runs no hooks in this journal, so commits are not checked for secrets.'
        printf 'core.hooksPath names a missing directory: %s\n' "$used"
        if (( protected )) || [[ $used == /*/journal-hooks ]]; then
            printf 'Run "%s protect" to repair it.\n' "$name"
        else
            printf 'Correct or unset it, then run "%s protect".\n' "$name"
        fi
        return $(( protected ? 1 : 3 ))
    fi
    (( protected )) || return 0
    expected=$(< "$bin/journal-hook")
    if [[ ! $used -ef $own ]]; then
        # A copied journal still names the hooks of the one it came from.
        if [[ -x $used/pre-commit && -x $used/commit-msg && $(< "$used/pre-commit") == "$expected" &&
              $(< "$used/commit-msg") == "$expected" ]]; then
            echo 'Warning: this journal borrows the Quire hooks of another directory, so commits are checked only while those exist.'
            printf 'Git reads hooks from %s\n' "$used"
            printf 'Run "%s protect" to give this journal its own.\n' "$name"
        else
            echo 'Warning: the Quire hooks in this journal do not run, so commits are not checked for secrets.'
            printf 'Git reads hooks from %s\n' "$used"
            printf 'Run "%s protect". It repairs the setting or names the one to remove.\n' "$name"
        fi
        return 1
    fi
    # Git looks for a relative path in whatever it takes for the working
    # tree, which a command given only the Git directory gets wrong. With
    # no local path at all, one set for the user or the system takes over.
    if [[ $used != /* ]]; then
        echo 'Warning: the Quire hooks in this journal can be bypassed, so commits may not be checked for secrets.'
        echo 'core.hooksPath does not hold the full path of the hooks.'
        printf 'Run "%s protect" to repair it.\n' "$name"
        return 1
    fi
    for hook in pre-commit commit-msg; do
        if [[ ! -f $own/$hook || ! -x $own/$hook || $(< "$own/$hook") != "$expected" ]]; then
            printf 'Warning: the Quire %s hook in this journal is missing or changed, so commits are not fully checked.\n' "$hook"
            printf 'Run "%s protect" to repair it.\n' "$name"
            return 1
        fi
    done
    if [[ ! -x $toolkit/pre-commit || ! -x $toolkit/commit-msg ]]; then
        printf 'Warning: commits in this journal are blocked. The Quire hooks are not at %s\n' "$toolkit"
        printf 'Run "%s protect" to repair it.\n' "$name"
        return 2
    fi
}
