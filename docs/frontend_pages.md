# Job Portal Management System
## Frontend Pages and Navigation Plan

**Project Name:** Job Portal Management System (JobEntry)  
**Database Name:** jobportal  
**Document:** Frontend Pages and Navigation Plan  
**Current Phase:** Frontend Development  
**Frontend Status:** In Progress  
**Backend Status:** Planned (Django + MySQL)

---

## 1. Introduction

The Job Portal Management System is a web-based application designed to connect job seekers with recruiters and companies.

The application provides separate interfaces for job seekers, recruiters and administrators. Job seekers can explore jobs and manage their applications, recruiters can manage job postings and applicants, and administrators can manage users, job listings and reported jobs.

The current implementation phase focuses on frontend development using sample data and browser-side interactions. Django backend integration with the existing MySQL database is planned for a later phase.

## 2. User Roles

| User Role | Responsibilities |
|---|---|
| Job Seeker | Search jobs, save jobs, manage profile, upload resume and view applications. |
| Recruiter | Manage company profile, post jobs, manage job listings and review applicants. |
| Administrator | Manage users, review job listings and handle reported jobs. |

**Status:** Role-based authentication and access permissions are planned for backend implementation.

## 3. Frontend Pages

### 3.1 Public Pages

| No. | Page Name | File Name | Purpose | Status |
|---|---|---|---|---|
| 1 | Home Page | index.html | Displays job listings, search, filters, saved jobs and navigation. | Implemented |
| 2 | Login | login.html | Provides the login interface for users. | Implemented |
| 3 | Registration | register.html | Allows new users to enter registration details. | Implemented |
| 4 | Forgot Password | forgot_password.html | Provides the password reset interface. | Implemented |

### 3.2 Job Seeker Module

| No. | Page Name | File Name | Purpose | Status |
|---|---|---|---|---|
| 1 | Job Seeker Dashboard | job_seeker_dashboard.html | Displays application statistics, recommended jobs and dashboard information. | Implemented |
| 2 | Job Seeker Profile | job_seeker_profile.html | Allows users to manage personal and professional details. | Implemented |
| 3 | My Applications | my_applications.html | Displays applications and their statuses. | Implemented |
| 4 | My Resume | my_resume.html | Provides resume selection and file validation. | Implemented |
| 5 | Notifications | notifications.html | Displays notifications and allows users to manage them. | Implemented |

### 3.3 Recruiter Module

| No. | Page Name | File Name | Purpose | Status |
|---|---|---|---|---|
| 1 | Recruiter Dashboard | recruiter_dashboard.html | Displays recruitment statistics, recent jobs and applicants. | Implemented |
| 2 | Recruiter Profile | recruiter_profile.html | Allows recruiters to manage company and recruiter details. | Implemented |
| 3 | Post a Job | post_job.html | Provides a form for creating job postings. | Implemented |
| 4 | Manage Jobs | manage_jobs.html | Allows recruiters to search, edit, close, reopen and delete job postings. | Implemented |
| 5 | Recruiter Applicants | recruiter_applicants.html | Displays applicants and provides search, filtering and status management. | Implemented |

### 3.4 Administrator Module

| No. | Page Name | File Name | Purpose | Status |
|---|---|---|---|---|
| 1 | Admin Dashboard | admin_dashboard.html | Displays platform statistics, recent activity and quick actions. | Implemented |
| 2 | Manage Users | admin_users.html | Allows administrators to search, filter and manage users. | Implemented |
| 3 | Manage Jobs | admin_jobs.html | Allows administrators to review, approve, reject and delete job listings. | Implemented |
| 4 | Reported Jobs | admin_reported_jobs.html | Allows administrators to review, resolve, reject and delete reported jobs. | Implemented |

## 4. Navigation and Page Connections

### 4.1 Public Navigation

| From Page | Navigation Item | Destination |
|---|---|---|
| Home | Find Jobs | Home Page |
| Home | Saved Jobs | Saved Jobs section |
| Home | Login | Login Page |
| Home | Register | Registration Page |

Additional navigation items such as Find Talent, Upload Jobs and Community require their final destinations to be connected or implemented.

### 4.2 Job Seeker Navigation

| From Page | Navigation Item | Destination |
|---|---|---|
| Job Seeker Dashboard | Dashboard | Dashboard Overview |
| Job Seeker Dashboard | My Profile | Job Seeker Profile |
| Job Seeker Dashboard | My Applications | My Applications |
| Job Seeker Dashboard | My Resume | My Resume |
| Job Seeker Dashboard | Notifications | Notifications |
| Job Seeker Dashboard | Back to Home | Home Page |

### 4.3 Recruiter Navigation

| From Page | Navigation Item | Destination |
|---|---|---|
| Recruiter Dashboard | Overview | Dashboard Overview |
| Recruiter Dashboard | Post a Job | Post a Job |
| Recruiter Dashboard | Manage Jobs | Manage Jobs |
| Recruiter Dashboard | View Applicants | Recruiter Applicants |
| Recruiter Dashboard | Company Profile | Recruiter Profile |

### 4.4 Administrator Navigation

| From Page | Navigation Item | Destination |
|---|---|---|
| Admin Dashboard | Manage Users | Admin Manage Users |
| Admin Dashboard | Job Listings | Admin Manage Jobs |
| Admin Dashboard | Reported Jobs | Admin Reported Jobs |
| Admin Dashboard | Home | Home Page |

## 5. Forms and Input Fields

### 5.1 Login Form
- Email
- Password
- Login button
- Continue with Google option

### 5.2 Registration Form
- Full Name
- Email
- Password
- Confirm Password
- Terms and Conditions checkbox
- Sign Up with Google option

### 5.3 Job Seeker Profile Form
- Full Name
- Email
- Phone Number
- Location
- Experience
- Education
- Professional Headline
- About
- Skills
- LinkedIn Profile
- GitHub Profile

### 5.4 Recruiter Profile Form
- Company Name
- Industry
- Website
- Location
- Company Email
- Phone Number
- Company Description
- Company Logo
- Recruiter Name
- Recruiter Email
- Recruiter Phone
- LinkedIn Profile

### 5.5 Post a Job Form
- Job Title
- Company Name
- Job Category
- Employment Type
- Job Description
- Requirements
- Required Skills
- Experience
- Salary Period
- Minimum Salary
- Maximum Salary
- Location
- Work Mode
- Number of Vacancies
- Application Deadline
- Contact Email

## 6. Search and Filter Functionality

The frontend includes the following search and filtering features:

| Module | Functionality |
|---|---|
| Home Page | Search jobs and filter job listings. |
| Saved Jobs | Display and remove saved job listings. |
| My Applications | Filter applications by status. |
| Manage Jobs | Search jobs by title or location. |
| Recruiter Applicants | Search applicants and filter by application status. |
| Admin Manage Users | Search users and filter by role and account status. |
| Admin Manage Jobs | Search job listings and filter by approval status. |
| Admin Reported Jobs | Search reports and filter by report status. |

## 7. Frontend Interactions and Validation

The frontend provides the following interactions:

- Save and remove jobs from saved listings.
- Store job seeker profile information in browser local storage.
- Store recruiter company profile information in browser local storage.
- Validate registration password confirmation.
- Validate resume file type and size.
- Validate job posting salary and application deadline.
- Edit, close, reopen and delete recruiter job listings.
- Shortlist and reject applicants.
- Activate and deactivate user accounts.
- Approve and reject job listings.
- Resolve, reject and delete reported jobs.
- Mark notifications as read and delete notifications.

## 8. Sample Data and Storage Approach

During the current frontend phase, fictional sample records are used to demonstrate application functionality.

Browser local storage is used for selected frontend features, including:
- Saved jobs.
- Job seeker profile details.
- Recruiter company profile details.
- Recruiter job postings.

Other pages use static sample data within their frontend implementation.

**Important:** These records are not live MySQL database records. Actual database operations will be implemented through the Django backend and APIs in the later development phase.

## 9. Planned Backend Integration

The frontend will eventually communicate with a Django backend through REST APIs.

The planned integration includes:

- User registration and authentication.
- Role-based access control.
- Job listing retrieval and management.
- Job application submission and tracking.
- Resume management.
- Recruiter and company management.
- Applicant management.
- Notifications.
- Saved jobs.
- Administrative operations.

The backend will connect to the existing MySQL database named `jobportal`, after verification of its schema and relationships.

**Status:** Planned — Not yet implemented.

## 10. Frontend Testing

The following frontend features have been tested during development:

- Navigation between implemented pages.
- Job search and filters.
- Saved jobs functionality.
- Profile information saving and loading.
- Application status filters.
- Resume file validation.
- Recruiter job management.
- Applicant search and status updates.
- Admin user search and account status changes.
- Admin job approval and rejection.
- Reported job management.

Further testing will include:
- Responsive layout on different screen sizes.
- Testing all homepage navigation links.
- Browser console checks.
- Live Vercel deployment verification.

## 11. Deployment Plan

The completed frontend will be uploaded to a GitHub repository and deployed using Vercel.

After deployment:
1. Open the live application.
2. Verify all important pages and interactions.
3. Record the actual Vercel URL.
4. Update README.md and DEPLOYMENT.md.
5. Share the live frontend URL through WhatsApp with the project guide or required group.

**Status:** Planned.

## 12. Future Improvements

- Implement Django backend.
- Integrate the existing MySQL database.
- Implement secure user authentication.
- Add role-based permissions.
- Replace sample data with actual database records.
- Implement REST API integration.
- Add real resume upload and storage.
- Implement real-time notifications.
- Complete frontend and backend testing.
- Deploy the integrated full-stack application.

---

**Document Status:** In Progress  
**Project:** Job Portal Management System (JobEntry)  
**Current Phase:** Frontend Development and Deployment Planning  
**Planned Backend:** Python Django and MySQL