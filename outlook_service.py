import subprocess


def _applescript_string(value):
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def compose_in_outlook(recipient_emails, subject, body, file_path, send_now=False):
    """Build the message in local Outlook; open it as a draft for review unless send_now is set."""
    emails = [e.strip() for e in recipient_emails.split(",") if e.strip()]
    recipients_applescript = "\n".join(
        f'make new recipient at newMail with properties {{email address:{{address:{_applescript_string(email)}}}}}'
        for email in emails
    )
    body_literal = _applescript_string(body).replace('\n', '\\r')
    final_step = "send newMail" if send_now else "open newMail\n        activate"

    applescript = f'''
    tell application "Microsoft Outlook"
        set newMail to make new outgoing message with properties {{subject:{_applescript_string(subject)}}}
        set content of newMail to {body_literal}
        {recipients_applescript}
        make new attachment at newMail with properties {{file:POSIX file {_applescript_string(file_path)}}}
        {final_step}
    end tell
    '''

    result = subprocess.run(['osascript', '-e', applescript], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
