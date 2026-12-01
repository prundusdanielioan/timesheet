import os
import io
import json
import sqlite3
import calendar
from datetime import datetime, date
from flask import Flask, render_template, request, jsonify, redirect, flash, make_response, send_file
from dotenv import load_dotenv

load_dotenv()

from holidays_ro import get_holidays_for_month
from azure_service import AzureDevOpsService
from git_activity import get_repo_paths, get_ticket_ids_for_day
from scheduled_tasks import get_scheduled_runs, apply_schedule
from db import get_db_connection
from pdf_service import generate_timesheet_pdf_data
from outlook_service import compose_in_outlook
from backup_service import backup_database

app = Flask(__name__)
app.secret_key = 'super_secret_dev_key' # for flash messages

DEFAULT_HOURS = 8.0


def get_rate_history():
    rate_history_str = os.getenv("HOURLY_RATE_HISTORY")
    if not rate_history_str:
        return {}
    # Strip outer single quotes if present
    if rate_history_str.startswith("'") and rate_history_str.endswith("'"):
        rate_history_str = rate_history_str[1:-1]
    try:
        return json.loads(rate_history_str)
    except json.JSONDecodeError as e:
        print(f"Error parsing HOURLY_RATE_HISTORY: {e}")
        return {}


def get_hourly_rate_for_date(date_str):
    active_rate = float(os.getenv("HOURLY_RATE", 35.0))
    for start_date, rate in sorted(get_rate_history().items()):
        if date_str >= start_date:
            active_rate = float(rate)
        else:
            break
    return active_rate


def count_holidays_as_working_days():
    return os.getenv("COUNT_HOLIDAYS_AS_WORKING_DAYS", "true").lower() in ("true", "1", "yes")


def get_billable_dates(year, month, holidays):
    """Weekdays of the month that are expected to be worked, as ISO date strings."""
    include_holidays = count_holidays_as_working_days()
    billable = []
    for day in range(1, calendar.monthrange(year, month)[1] + 1):
        day_str = date(year, month, day).isoformat()
        if date(year, month, day).weekday() < 5 and (include_holidays or day_str not in holidays):
            billable.append(day_str)
    return billable


def parse_month(month_str):
    try:
        year, mon = int(month_str[:4]), int(month_str[5:7])
        date(year, mon, 1)
    except (ValueError, IndexError, TypeError):
        year, mon = datetime.now().year, datetime.now().month
    return year, mon, f"{year}-{mon:02d}"


def backup_after_write():
    try:
        backup_database()
    except (OSError, sqlite3.Error) as e:
        flash(f"Backup-ul bazei de date a eșuat: {e}", "error")


@app.route('/')
def index():
    sel_year, sel_mon, selected_month = parse_month(request.args.get('month', datetime.now().strftime('%Y-%m')))

    # Previous / Next month strings for navigation
    if sel_mon == 1:
        prev_month = f"{sel_year - 1}-12"
    else:
        prev_month = f"{sel_year}-{sel_mon - 1:02d}"
    if sel_mon == 12:
        next_month = f"{sel_year + 1}-01"
    else:
        next_month = f"{sel_year}-{sel_mon + 1:02d}"

    conn = get_db_connection()
    # Only fetch logs for the selected month
    logs = conn.execute('SELECT * FROM logs WHERE date LIKE ? ORDER BY date DESC', (selected_month + '%',)).fetchall()

    month_totals = conn.execute(
        'SELECT COALESCE(SUM(hours), 0) as total_hours, COALESCE(SUM(payment), 0) as total_payment, COUNT(*) as days_logged FROM logs WHERE date LIKE ?',
        (selected_month + '%',)
    ).fetchone()
    conn.close()

    today_str = date.today().isoformat()
    hourly_rate = float(os.getenv("HOURLY_RATE", 35.0))

    # Calendar data for the selected month
    holidays = get_holidays_for_month(sel_year, sel_mon)
    logged_dates = [log['date'] for log in logs]
    logs_by_date = {
        log['date']: {'hours': log['hours'], 'payment': log['payment'], 'tasks_summary': log['tasks_summary'] or ''}
        for log in logs
    }
    month_days = calendar.Calendar(firstweekday=0).monthdayscalendar(sel_year, sel_mon)

    billable_dates = get_billable_dates(sel_year, sel_mon, holidays)
    working_days = len(billable_dates)
    holidays_counted = sum(1 for d in billable_dates if d in holidays)
    missing_dates = [d for d in billable_dates if d <= today_str and d not in logs_by_date]

    daily_amount = os.getenv("DAILY_AMOUNT")
    estimated_payment = sum(
        float(daily_amount) if daily_amount else get_hourly_rate_for_date(d) * DEFAULT_HOURS
        for d in billable_dates
    )

    # Human-readable month label
    month_label = date(sel_year, sel_mon, 1).strftime('%B %Y')

    total_payment = month_totals['total_payment']
    progress_percent = (total_payment / estimated_payment * 100) if estimated_payment > 0 else 0.0
    progress_percent_clamped = min(progress_percent, 100.0)

    return render_template('index.html', logs=logs, today=today_str, hourly_rate=hourly_rate,
                           total_hours=month_totals['total_hours'],
                           total_payment=month_totals['total_payment'],
                           days_logged=month_totals['days_logged'],
                           current_month=month_label,
                           selected_month=selected_month,
                           prev_month=prev_month,
                           next_month=next_month,
                           holidays=holidays,
                           logged_dates=logged_dates,
                           logs_by_date=logs_by_date,
                           missing_dates=missing_dates,
                           month_days=month_days,
                           cal_year=sel_year,
                           cal_month=sel_mon,
                           working_days=working_days,
                           holidays_counted=holidays_counted,
                           estimated_payment=estimated_payment,
                           progress_percent=progress_percent,
                           progress_percent_clamped=progress_percent_clamped,
                           default_recipients=os.getenv("DEFAULT_RECIPIENT_EMAILS", ""),
                           default_hourly_rate=hourly_rate,
                           rate_history=get_rate_history())

def get_azure_service():
    return AzureDevOpsService(os.getenv("AZURE_ORGANIZATION"), os.getenv("AZURE_PROJECT"), os.getenv("AZURE_PAT_TOKEN"))


@app.route('/api/day-tasks')
def fetch_day_tasks():
    """Tickets worked on that day according to git, titled from Azure DevOps. Read-only: fills the form, saves nothing."""
    day_str = request.args.get('date', '')
    try:
        day = date.fromisoformat(day_str)
    except ValueError:
        return jsonify({"error": f"Invalid date: {day_str!r}"}), 400
    if not get_repo_paths():
        return jsonify({"error": "GIT_REPO_PATHS is not set in .env (e.g. GIT_REPO_PATHS=~/PhpstormProjects/Ongedo)."}), 400

    warnings = []
    try:
        git_ticket_ids = get_ticket_ids_for_day(day)
        try:
            runs = get_scheduled_runs()
        except (OSError, json.JSONDecodeError) as e:
            runs = {}
            warnings.append(f"Task-urile programate nu au putut fi citite ({e}); lista nu ține cont de ele.")
        ticket_ids, held_back, from_schedule = apply_schedule(day, git_ticket_ids, runs)
        titles = get_azure_service().get_work_item_titles(ticket_ids) if ticket_ids else {}
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({
        "tasks": [titles[ticket_id] for ticket_id in ticket_ids if ticket_id in titles],
        "ticket_ids": ticket_ids,
        "not_found": [ticket_id for ticket_id in ticket_ids if ticket_id not in titles],
        "held_back": {ticket_id: run_day.isoformat() for ticket_id, run_day in held_back.items()},
        "from_schedule": from_schedule,
        "warnings": warnings,
    })


@app.route('/api/azure-tasks')
def fetch_azure_tasks():
    try:
        email = os.getenv("AZURE_EMAIL")
        items = get_azure_service().get_my_active_tasks(email)

        # Filter out blocked or waiting items based on System.BoardColumn
        filtered_items = []
        for item in items:
            fields = item.get('fields', {})
            board_column = fields.get('System.BoardColumn', '')

            # Only include tasks in Engineering (PR)
            if board_column.lower() not in ['engineering (pr)']:
                continue

            item_type = fields.get('System.WorkItemType', 'Item')
            item_id = item.get('id', '')
            title = fields.get('System.Title', '')

            filtered_items.append(f"{item_type} {item_id}: {title}")

        return jsonify({"tasks": filtered_items})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/log', methods=['POST'])
def log_day():
    date = request.form.get('date')
    if not date:
        flash("Date is required!", "error")
        return redirect('/')

    try:
        hours = float(request.form.get('hours') or DEFAULT_HOURS)
        payment_form = request.form.get('payment')
        payment = float(payment_form) if payment_form else hours * get_hourly_rate_for_date(date)
    except ValueError:
        flash("Hours and payment must be numbers.", "error")
        return redirect(f'/?month={date[:7]}')
    tasks_summary = request.form.get('tasks_summary', '')

    try:
        conn = get_db_connection()
        # Upsert: If date exists, update it. If not, insert.
        conn.execute('''
            INSERT INTO logs (date, hours, payment, tasks_summary)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                hours=excluded.hours,
                payment=excluded.payment,
                tasks_summary=excluded.tasks_summary
        ''', (date, hours, payment, tasks_summary))
        conn.commit()
        conn.close()
        flash("Successfully logged time for " + date + "!", "success")
        backup_after_write()
    except sqlite3.Error as e:
        flash("Error saving log: " + str(e), "error")

    return redirect(f'/?month={date[:7]}')


@app.route('/delete-log', methods=['POST'])
def delete_log():
    date = request.form.get('date')
    selected_month = request.form.get('month', date[:7] if date else '')
    if date:
        try:
            conn = get_db_connection()
            conn.execute('DELETE FROM logs WHERE date = ?', (date,))
            conn.commit()
            conn.close()
            flash(f"Înregistrarea din {date} a fost ștearsă cu succes!", "success")
            backup_after_write()
        except sqlite3.Error as e:
            flash(f"Eroare la ștergerea înregistrării: {str(e)}", "error")

    return redirect(f'/?month={selected_month}' if selected_month else '/')


@app.route('/fill-missing', methods=['POST'])
def fill_missing():
    sel_year, sel_mon, selected_month = parse_month(request.form.get('month', ''))
    today_str = date.today().isoformat()
    holidays = get_holidays_for_month(sel_year, sel_mon)

    try:
        conn = get_db_connection()
        logged = {row['date'] for row in conn.execute('SELECT date FROM logs WHERE date LIKE ?', (selected_month + '%',))}
        to_fill = [d for d in get_billable_dates(sel_year, sel_mon, holidays) if d <= today_str and d not in logged]

        for day_str in to_fill:
            previous = conn.execute(
                "SELECT tasks_summary FROM logs WHERE date < ? AND COALESCE(tasks_summary, '') != '' ORDER BY date DESC LIMIT 1",
                (day_str,)
            ).fetchone()
            conn.execute(
                'INSERT INTO logs (date, hours, payment, tasks_summary) VALUES (?, ?, ?, ?) ON CONFLICT(date) DO NOTHING',
                (day_str, DEFAULT_HOURS, DEFAULT_HOURS * get_hourly_rate_for_date(day_str),
                 previous['tasks_summary'] if previous else '')
            )
        conn.commit()
        conn.close()
    except sqlite3.Error as e:
        flash(f"Eroare la completarea zilelor: {e}", "error")
        return redirect(f'/?month={selected_month}')

    if to_fill:
        flash(f"Am completat {len(to_fill)} zile ({', '.join(d[8:] for d in to_fill)}) cu {DEFAULT_HOURS:g}h. Verifică task-urile copiate din ziua anterioară.", "success")
        backup_after_write()
    else:
        flash("Nu există zile lucrătoare nelogate până azi.", "success")
    return redirect(f'/?month={selected_month}')


def save_to_export_dir(pdf_bytes, filename):
    local_dir = os.getenv("LOCAL_EXPORT_DIR")
    if not local_dir:
        return None
    os.makedirs(local_dir, exist_ok=True)
    local_path = os.path.join(local_dir, filename)
    with open(local_path, "wb") as f:
        f.write(pdf_bytes)
    return local_path


def pdf_download_response(pdf_bytes, filename):
    try:
        saved_path = save_to_export_dir(pdf_bytes, filename)
    except OSError as e:
        print(f"Error saving PDF locally: {e}")
        saved_path = None

    response = make_response(send_file(io.BytesIO(pdf_bytes), mimetype='application/pdf', as_attachment=True, download_name=filename))
    if saved_path:
        response.headers['X-Local-Saved-Path'] = saved_path
        response.headers['Access-Control-Expose-Headers'] = 'X-Local-Saved-Path, Content-Disposition'
    return response


def build_merged_pdf(prepend_timesheet, selected_month, uploaded_files):
    """Returns (pdf_bytes, filename), or (None, None) when there is nothing to merge."""
    from pypdf import PdfMerger

    merger = PdfMerger()
    if prepend_timesheet:
        timesheet_bytes, _ = generate_timesheet_pdf_data(selected_month)
        merger.append(io.BytesIO(timesheet_bytes))

    has_files = False
    for file in uploaded_files:
        if file and file.filename.lower().endswith('.pdf'):
            merger.append(io.BytesIO(file.read()))
            has_files = True

    if not prepend_timesheet and not has_files:
        merger.close()
        return None, None

    output = io.BytesIO()
    merger.write(output)
    merger.close()

    company_name = os.getenv("COMPANY_NAME", "Company")
    filename = f"Merged_Timesheet_{company_name}_{selected_month}.pdf" if prepend_timesheet else "Merged_Documents.pdf"
    return output.getvalue(), filename


@app.route('/export')
def export_pdf():
    selected_month = request.args.get('month', datetime.now().strftime('%Y-%m'))
    try:
        pdf_bytes, filename = generate_timesheet_pdf_data(selected_month)
        return pdf_download_response(pdf_bytes, filename)
    except Exception as e:
        return make_response(f"Error generating PDF: {str(e)}", 500)

@app.route('/merge-pdfs', methods=['POST'])
def merge_pdfs():
    prepend_timesheet = request.form.get('prepend_timesheet') == 'true'
    selected_month = request.form.get('selected_month', datetime.now().strftime('%Y-%m'))

    try:
        pdf_bytes, filename = build_merged_pdf(prepend_timesheet, selected_month, request.files.getlist('pdf_files'))
        if pdf_bytes is None:
            return jsonify({"error": "No PDFs uploaded or selected to merge."}), 400
        return pdf_download_response(pdf_bytes, filename)
    except Exception as e:
        return jsonify({"error": f"Failed to merge PDFs: {str(e)}"}), 500


@app.route('/merge-and-email', methods=['POST'])
def merge_and_email():
    prepend_timesheet = request.form.get('prepend_timesheet') == 'true'
    send_now = request.form.get('send_now') == 'true'
    sel_year, sel_mon, selected_month = parse_month(request.form.get('selected_month', ''))
    recipient_emails = request.form.get('recipient_emails', '')

    if not recipient_emails:
        return jsonify({"error": "Adresele de email destinatare sunt obligatorii."}), 400

    try:
        pdf_bytes, filename = build_merged_pdf(prepend_timesheet, selected_month, request.files.getlist('pdf_files'))
        if pdf_bytes is None:
            return jsonify({"error": "Nu ai încărcat sau selectat niciun PDF pentru îmbinare."}), 400

        # Outlook attaches a physical file, so the PDF has to be written somewhere first.
        try:
            local_path = save_to_export_dir(pdf_bytes, filename)
        except OSError as e:
            return jsonify({"error": f"Nu s-a putut salva PDF-ul local pentru a fi atașat: {str(e)}"}), 500
        saved_locally = local_path is not None
        if not saved_locally:
            local_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)
            with open(local_path, "wb") as f:
                f.write(pdf_bytes)

        month_label = date(sel_year, sel_mon, 1).strftime('%B %Y')
        company_name = os.getenv("COMPANY_NAME", "Company")
        subject = f"Timesheet & Invoice - {company_name} - {month_label}"
        body = f"Hello,\n\nPlease find attached the timesheet and invoice for the month of {month_label}.\n\nBest regards,\n{os.getenv('CONSULTANT_NAME', 'Consultant')}"

        compose_in_outlook(
            recipient_emails=recipient_emails,
            subject=subject,
            body=body,
            file_path=local_path,
            send_now=send_now
        )

        if send_now:
            success_msg = f"Email trimis cu succes prin Outlook local către: <strong>{recipient_emails}</strong>."
        else:
            success_msg = f"Email-ul către <strong>{recipient_emails}</strong> e deschis în Outlook ca draft — verifică-l și apasă Send."
        if saved_locally:
            success_msg += f"<br>O copie a fost salvată și în folderul OneDrive: <strong>{local_path}</strong>"
        else:
            success_msg += f"<br>O copie temporară a fost salvată în: <strong>{local_path}</strong>"

        return jsonify({"message": success_msg})
    except Exception as e:
        return jsonify({"error": f"Eroare la pregătirea email-ului în Outlook: {str(e)}"}), 500


if __name__ == '__main__':
    port = int(os.getenv('PORT', 5001))
    debug = os.getenv('FLASK_DEBUG', 'False').lower() in ('true', '1', 't')
    app.run(host='127.0.0.1', port=port, debug=debug)
