# bash completion for the Email-Handler CLI.
# Usage:
#   alias email-handler='python /path/to/Email-Handler/main.py'
#   eval "$(python /path/to/Email-Handler/main.py --completions bash)"

_email_handler() {
    local cur="${COMP_WORDS[COMP_CWORD]}"
    local prev="${COMP_WORDS[COMP_CWORD-1]}"

    case "$prev" in
        --completions)
            COMPREPLY=( $(compgen -W "bash fish zsh" -- "$cur") )
            return 0
            ;;
        --template|--init)
            COMPREPLY=( $(compgen -d -- "$cur") )
            return 0
            ;;
    esac

    if [[ "$cur" == -* ]]; then
        COMPREPLY=( $(compgen -W "--init --template --wizard --dry-run --preview --open --check --resume --test --completions --help" -- "$cur") )
    else
        COMPREPLY=( $(compgen -d -- "$cur") )
    fi
}

complete -o filenames -F _email_handler email-handler
