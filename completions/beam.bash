# bash completion for beam, needs bash 4 or newer

_beam_hosts() {
    # From the bash-completion package, which also reads known_hosts
    if declare -F _known_hosts_real >/dev/null; then
        _known_hosts_real -a -- "$1"
        return
    fi
    local user= cur=${1##*@} hosts
    [[ $1 == *@* ]] && user=${1%@*}@
    hosts=$(sed -nE 's/^[[:space:]]*[Hh][Oo][Ss][Tt][[:space:]]+//p' ~/.ssh/config 2>/dev/null |
        tr -s ' \t' '\n' | grep -v '[*?!]')
    mapfile -t COMPREPLY < <(
        compgen -P "$user" -W '$hosts' -- "$cur"
        compgen -P "$user" -A hostname -- "$cur"
    )
}

_beam() {
    local cur=$2 prev=${COMP_WORDS[COMP_CWORD-1]} cmd=${COMP_WORDS[1]}
    local opts='-h --help' i
    COMPREPLY=()

    # --opt=value is split into three words
    [[ $prev == '=' ]] && prev=${COMP_WORDS[COMP_CWORD-2]}

    if ((COMP_CWORD == 1)); then
        if [[ $cur == -* ]]; then
            opts+=' -V --version'
        else
            opts='ssh et mosh open pull push browse hook watch clangd status env'
        fi
        mapfile -t COMPREPLY < <(compgen -W "$opts" -- "$cur")
        return
    fi

    for ((i = 2; i < COMP_CWORD; i++)); do
        if [[ ${COMP_WORDS[i]} == -- ]]; then
            compopt -o default
            return
        fi
    done

    case $cmd in
        ssh|et|mosh)
            case $prev in
                -e|--editor)
                    opts='code cursor zed zeditor subl codium windsurf clion idea pycharm
                          goland rustrover emacsclient mate kate'
                    mapfile -t COMPREPLY < <(compgen -W "$opts" -- "$cur")
                    return
                    ;;
                -J|--jump-host)
                    _beam_hosts "$cur"
                    return
                    ;;
                -d|--directory|-p|--port|--et|--mosh)
                    return
                    ;;
            esac
            opts+=' -d --directory -e --editor -p --port --rmate'
            [[ $cmd == ssh ]] && opts+=' --socket'
            [[ $cmd != ssh ]] && opts+=' --et'
            [[ $cmd == mosh ]] && opts+=' --mosh -J --jump-host'
            ;;
        open)
            [[ $prev == -l || $prev == --line || $prev == -c || $prev == --col ]] && return
            opts+=' -l --line -c --col -w --wait --local'
            ;;
        pull|push)
            opts+=' -d --delete -a --all -q --quiet -s --shallow -n --dry-run --local'
            ;;
        hook)
            if [[ $prev == --install || $prev == --uninstall ]]; then
                mapfile -t COMPREPLY < <(compgen -W 'sublime' -- "$cur")
                return
            fi
            opts+=' --install --uninstall'
            ;;
        watch)
            [[ $prev == -i || $prev == --interval ]] && return
            opts+=' -i --interval'
            ;;
        browse|status)
            opts+=' --local'
            ;;
        clangd)
            if ((COMP_CWORD > 2)); then
                compopt -o default
                return
            fi
            ;;
    esac

    if [[ $cur == -* ]]; then
        mapfile -t COMPREPLY < <(compgen -W "$opts" -- "$cur")
        return
    fi

    case $cmd in
        ssh|et|mosh) _beam_hosts "$cur" ;;
        open|pull|push|browse) compopt -o default ;;
        hook)
            if ((COMP_CWORD == 2)); then
                mapfile -t COMPREPLY < <(compgen -W 'open save create' -- "$cur")
            else
                compopt -o default
            fi
            ;;
        watch) compopt -o dirnames ;;
        clangd) mapfile -t COMPREPLY < <(compgen -c -- "$cur") ;;
    esac
}

complete -F _beam beam
