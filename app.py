
import os
import re
from urllib.parse import urlparse

from flask import Flask, render_template


DEFAULT_JOBENTRY_API_BASE = 'http://127.0.0.1:8000/api'
_API_PATH_RE = re.compile(r'^/[A-Za-z0-9._~/-]+$')
_LOCAL_API_HOSTS = {'localhost', '::1', '0:0:0:0:0:0:0:1', '0.0.0.0'}


def _is_local_api_host(host):
    return (
        host in _LOCAL_API_HOSTS
        or host.endswith('.localhost')
        or host.startswith('127.')
    )


def _is_safe_relative_api_base(value):
    if (
        value.startswith('//')
        or '\\' in value
        or any(ch.isspace() or ord(ch) < 32 for ch in value)
        or not _API_PATH_RE.match(value)
    ):
        return False

    return all(
        segment not in ('', '.', '..')
        for segment in value.split('/')[1:]
    )


def _resolve_jobentry_api_base():
    env_mode = os.getenv('JOBENTRY_ENV', 'development').strip().lower()
    if env_mode not in ('development', 'production'):
        raise RuntimeError(
            "JOBENTRY_ENV must be either 'development' or 'production'."
        )

    is_production = env_mode == 'production'
    raw_base = os.getenv('JOBENTRY_API_BASE')

    if not raw_base or not raw_base.strip():
        if is_production:
            raise RuntimeError(
                'JOBENTRY_API_BASE must be explicitly set in production.'
            )
        return env_mode, DEFAULT_JOBENTRY_API_BASE

    api_base = raw_base.strip().rstrip('/')
    if not api_base:
        raise RuntimeError('JOBENTRY_API_BASE must be a valid URL or path.')

    if api_base.startswith('/'):
        if not _is_safe_relative_api_base(api_base):
            raise RuntimeError(
                'JOBENTRY_API_BASE must be a safe root-relative path such as /api.'
            )
        return env_mode, api_base

    parsed = urlparse(api_base)
    try:
        parsed.port
    except ValueError:
        raise RuntimeError('JOBENTRY_API_BASE must be a valid URL.')

    scheme = parsed.scheme.lower()
    host = (parsed.hostname or '').lower()
    invalid_url = (
        scheme not in ('http', 'https')
        or not host
        or any(ch.isspace() for ch in api_base)
        or not all(ch.isalnum() or ch in '.-:' for ch in host)
        or bool(parsed.username)
        or bool(parsed.password)
        or bool(parsed.params)
        or bool(parsed.query)
        or bool(parsed.fragment)
        or (parsed.path and not _is_safe_relative_api_base(parsed.path))
    )
    if invalid_url:
        raise RuntimeError('JOBENTRY_API_BASE must be a valid URL.')

    if is_production:
        if scheme != 'https':
            raise RuntimeError(
                'JOBENTRY_API_BASE must use https:// in production.'
            )
        if _is_local_api_host(host):
            raise RuntimeError(
                'JOBENTRY_API_BASE must not point to localhost in production.'
            )
        if host.endswith('.invalid'):
            raise RuntimeError(
                'JOBENTRY_API_BASE must not use a placeholder host in production.'
            )

    return env_mode, api_base


JOBENTRY_ENV, JOBENTRY_API_BASE = _resolve_jobentry_api_base()


def _resolve_uploads_enabled():
    raw_value = os.getenv('JOBENTRY_UPLOADS_ENABLED')
    if raw_value is None:
        return JOBENTRY_ENV != 'production'

    normalized = raw_value.strip().lower()
    if normalized in ('1', 'true', 'yes'):
        return True
    if normalized in ('0', 'false', 'no'):
        return False
    raise RuntimeError(
        'JOBENTRY_UPLOADS_ENABLED must be set to a boolean value.'
    )


JOBENTRY_UPLOADS_ENABLED = _resolve_uploads_enabled()

app = Flask(__name__)
app.config['JOBENTRY_ENV'] = JOBENTRY_ENV
app.config['JOBENTRY_API_BASE'] = JOBENTRY_API_BASE
app.config['JOBENTRY_UPLOADS_ENABLED'] = JOBENTRY_UPLOADS_ENABLED


@app.after_request
def add_security_headers(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('Referrer-Policy', 'same-origin')
    response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
    return response


@app.context_processor
def inject_jobentry_api_base():
    return {
        'jobentry_api_base': app.config['JOBENTRY_API_BASE'],
        'jobentry_uploads_enabled': app.config['JOBENTRY_UPLOADS_ENABLED'],
    }


@app.route("/favicon.ico")
def favicon():
    return "", 204


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/login")
def login():
    return render_template("login.html")


@app.route("/register")
def register():
    return render_template("register.html")


@app.route("/forgot-password")
def forgot_password():
    return render_template("forgot_password.html")


@app.route("/job-seeker-dashboard")
def job_seeker_dashboard():
    return render_template("job_seeker_dashboard.html")


@app.route("/job-seeker-profile")
def job_seeker_profile():
    return render_template("job_seeker_profile.html")


@app.route("/my-applications")
def my_applications():
    return render_template("my_applications.html")


@app.route("/my-resume")
def my_resume():
    return render_template("my_resume.html")


@app.route("/notifications")
def notifications():
    return render_template("notifications.html")


@app.route("/recruiter-dashboard")
def recruiter_dashboard():
    return render_template("recruiter_dashboard.html")


@app.route("/recruiter-profile")
def recruiter_profile():
    return render_template("recruiter_profile.html")


@app.route("/post-job")
def post_job():
    return render_template("post_job.html")


@app.route("/manage-jobs")
def manage_jobs():
    return render_template("manage_jobs.html")


@app.route("/recruiter-applicants")
def recruiter_applicants():
    return render_template("recruiter_applicants.html")


@app.route("/admin-dashboard")
def admin_dashboard():
    return render_template("admin_dashboard.html")


@app.route("/admin-users")
def admin_users():
    return render_template("admin_users.html")


@app.route("/admin-jobs")
def admin_jobs():
    return render_template("admin_jobs.html")


@app.route("/admin-reported-jobs")
def admin_reported_jobs():
    return render_template("admin_reported_jobs.html")


if __name__ == "__main__":
    app.run(debug=True)
