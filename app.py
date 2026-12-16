
from flask import Flask, render_template

app = Flask(__name__)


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
