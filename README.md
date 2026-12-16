# JobEntry – Job Portal Management System

## 1. Project Overview

**JobEntry** is a web-based Job Portal Management System designed to connect job seekers with recruiters and simplify the recruitment process.

The platform provides separate interfaces for job seekers, recruiters, and administrators. Job seekers can explore job opportunities, save jobs, manage their profiles, and track applications. Recruiters can manage job postings and applicants, while administrators can manage users and job listings.

The project is currently following a **frontend-first development approach**. The frontend is being developed before the planned Django backend integration.

## 2. Project Objectives

The main objectives are:

- Provide a user-friendly job search platform.
- Allow job seekers to explore and save job opportunities.
- Enable job seekers to manage profiles and resumes.
- Allow recruiters to post and manage job listings.
- Help recruiters review and manage applicants.
- Provide administrators with platform management features.
- Integrate the application with an existing MySQL database through a Django backend in a future phase.

## 3. Project Features

### 3.1 Public Features

- Home page with job listings.
- Job search and filtering.
- Job categories and featured companies.
- User login and registration interfaces.
- Forgot password interface.

### 3.2 Job Seeker Features

- Job seeker dashboard.
- Profile management.
- View job applications.
- Application status filters.
- Resume selection interface.
- Saved jobs.
- Notifications.

### 3.3 Recruiter Features

- Recruiter dashboard.
- Recruiter and company profile management.
- Post new jobs.
- Manage job postings.
- Search and review applicants.
- Shortlist or reject applicants.

### 3.4 Administrator Features

- Administrator dashboard.
- Manage users.
- Manage job listings.
- Approve or reject job listings.
- Manage reported job listings.

**Note:** Some features currently use fictional sample data or browser-side storage. They are not yet connected to the backend database.

## 4. Technology Stack

| Technology | Purpose | Status |
|---|---|---|
| HTML5 | Page structure | Implemented |
| CSS3 | Styling and layout | Implemented |
| JavaScript | Frontend interactions | Implemented |
| Python | Backend programming | Planned |
| Django | Backend framework | Planned |
| MySQL | Database management | Existing database |
| Postman | API testing | Planned |
| Git and GitHub | Version control and repository hosting | Planned |
| Vercel | Frontend deployment | Planned |

**Architecture:** The intended final application will use HTML, CSS and JavaScript for the frontend, Django for backend processing and MySQL for persistent data storage.

## 5. Project Design

The application uses a modern job portal interface with:

- Emerald green accent colour.
- White content panels.
- Light grey page backgrounds.
- Dark text.
- Responsive dashboard layouts.
- Job listing and filtering sections.

Primary theme colour: `#00B887`

## 6. Project Folder Structure

```text
JobPortalWebsite/
│
├── docs/
│   ├── frontend_pages.md
│   ├── API_DOCUMENTATION.md
│   └── database_analysis.md
│
├── templates/
│   ├── index.html
│   ├── login.html
│   ├── register.html
│   ├── forgot_password.html
│   ├── job_seeker_dashboard.html
│   ├── job_seeker_profile.html
│   ├── my_applications.html
│   ├── my_resume.html
│   ├── notifications.html
│   ├── recruiter_dashboard.html
│   ├── recruiter_profile.html
│   ├── post_job.html
│   ├── manage_jobs.html
│   ├── recruiter_applicants.html
│   ├── admin_dashboard.html
│   ├── admin_users.html
│   ├── admin_jobs.html
│   └── admin_reported_jobs.html
│
├── static/
│   ├── css/
│   │   └── style.css
│   │
│   └── js/
│       └── script.js
│
├── app.py
├── db.py
├── requirements.txt
├── .gitignore
├── README.md
├── DEPLOYMENT.md
└── .env
```

The structure represents the current project layout and planned documentation files. Some files may be added or adjusted during development.

## 7. Database Information

**Database Name:** `jobportal`  
**Database Type:** MySQL

The existing database contains the following tables:

1. applications
2. assessments
3. candidate_skills
4. categories
5. companies
6. interviews
7. job_offers
8. job_seekers
9. jobs
10. notifications
11. recruiters
12. resumes
13. saved_jobs
14. users

The database also contains three views:

- `vw_candidate_applications`
- `vw_job_listings`
- `vw_recruitment_summary`

The database structure and relationships are documented separately in `docs/database_analysis.md`.

The existing database will be integrated with the planned Django backend after its schema and relationships are verified.

## 8. Current Development Status

| Component | Status |
|---|---|
| Home page | Implemented |
| Login interface | Implemented |
| Registration interface | Implemented |
| Forgot password interface | Implemented |
| Job seeker dashboard | Implemented |
| Job seeker profile | Implemented |
| My Applications page | Implemented |
| My Resume page | Implemented |
| Notifications page | Implemented |
| Recruiter dashboard | Implemented |
| Recruiter profile | Implemented |
| Post Job page | Implemented |
| Manage Jobs page | Implemented |
| Recruiter Applicants page | Implemented |
| Admin dashboard | Implemented |
| Admin Manage Users page | Implemented |
| Admin Manage Jobs page | Implemented |
| Admin Reported Jobs page | Implemented |
| Django backend | Planned |
| REST API integration | Planned |
| MySQL backend integration | Planned |
| Full-stack testing | Planned |
| Vercel deployment | Pending |

**Important:** Implemented frontend interfaces and browser-side interactions do not mean that authentication, file uploads, or database operations are implemented.

## 9. Running the Project Locally

### Prerequisites

- Python installed.
- Visual Studio Code.
- Required Python packages.
- Project files available locally.

### Steps

**Step 1: Open the project folder**

Open `JobPortalWebsite` in Visual Studio Code.

**Step 2: Activate the virtual environment**

For Windows PowerShell:

```powershell
.\venv\Scripts\Activate.ps1
```

**Step 3: Install dependencies**

```powershell
pip install -r requirements.txt
```

**Step 4: Run the current frontend server**

```powershell
python app.py
```

**Step 5: Open the application**

Visit:

```text
http://127.0.0.1:5000/
```

The current Flask application is being used to serve and test the frontend pages. The intended backend framework for the final project is Django.

## 10. Frontend Data Handling

The current frontend uses fictional sample data and browser-side storage for selected interactions.

Examples include:

- Saved jobs.
- Job seeker profile information.
- Company profile information.
- Recruiter job postings.
- Applicant status updates.
- Notification status.

These interactions are currently browser-side and do not represent permanent MySQL database operations.

They will be connected to backend APIs in the future.

## 11. Future Development Plan

The next development phases are:

### Phase 1 – Frontend Development
- Complete all frontend pages.
- Improve navigation and responsiveness.
- Test frontend interactions.
- Verify links between pages.

### Phase 2 – Frontend Deployment
- Prepare the frontend for production.
- Configure Git and GitHub.
- Deploy the frontend on Vercel.
- Test the deployed application.
- Share the actual deployment URL with the instructor and project group.

### Phase 3 – Backend Development
- Set up the Django project.
- Configure the MySQL database connection.
- Map Django models to the existing database.
- Implement authentication.
- Develop REST APIs.

### Phase 4 – Full-Stack Integration
- Connect frontend pages to Django APIs.
- Replace sample data with database records.
- Implement persistent application functionality.
- Test user, recruiter and administrator workflows.

### Phase 5 – Final Testing
- Perform functional testing.
- Test database operations.
- Verify permissions and security.
- Fix errors and improve performance.
- Prepare final project documentation.

## 12. Project Documentation

The following documentation is maintained in the `docs/` folder:

| Document | Description |
|---|---|
| `frontend_pages.md` | Frontend pages, features and navigation. |
| `API_DOCUMENTATION.md` | Proposed REST API endpoints. |
| `database_analysis.md` | Existing MySQL database analysis. |

Additional documentation may be added as the project progresses.

## 13. Project Status

**Current Phase:** Frontend Development and Deployment Preparation

**Current Frontend Server:** Flask development server

**Planned Final Backend:** Python Django

**Database:** MySQL (`jobportal`)

**Frontend Deployment:** Vercel – Pending

**Backend Integration:** Planned

---

**JobEntry – Connecting Job Seekers and Recruiters.**