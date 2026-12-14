# fish completion for the Email-Handler CLI.
# Usage:
#   alias email-handler 'python /path/to/Email-Handler/main.py'
#   python /path/to/Email-Handler/main.py --completions fish | source

complete -c email-handler -f
complete -c email-handler -l init -r -a "(__fish_complete_directories)" -d "Create a new job folder"
complete -c email-handler -l template -r -a "(__fish_complete_directories)" -d "Starter template folder"
complete -c email-handler -l wizard -d "Interactive job setup"
complete -c email-handler -l dry-run -d "Preview without sending"
complete -c email-handler -l preview -d "Write preview.html and exit"
complete -c email-handler -l open -d "Open preview.html in a browser"
complete -c email-handler -l check -d "Check auth, data and recipients"
complete -c email-handler -l resume -d "Skip already-sent recipients"
complete -c email-handler -l test -d "Use the test data source"
complete -c email-handler -l completions -r -a "bash fish zsh" -d "Print a completion script"
complete -c email-handler -s h -l help -d "Show help"
complete -c email-handler -a "(__fish_complete_directories)"
