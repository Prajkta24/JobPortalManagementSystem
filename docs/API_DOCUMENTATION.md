# Job Portal Management System
## API Documentation

**Project Name:** Job Portal Management System (JobEntry)  
**Database Name:** jobportal  
**Planned Backend:** Python Django  
**Database:** MySQL  
**API Architecture:** REST API  

> **Implementation note:** The Django API is now implemented under
> `backend/api/`. For the authoritative list of implemented routes,
> permissions, upload scanning behavior, and response codes, see
> [`BACKEND_API_REFERENCE.md`](BACKEND_API_REFERENCE.md). This document remains
> the original requirements/proposal reference and contains some proposed
> paths that differ from the final implemented API.
**Current Status:** Proposed — Backend Not Implemented

---

## 1. Introduction

This document describes the proposed REST APIs for the Job Portal Management System.

The APIs will allow the frontend application to communicate with the Django backend and perform database operations using the existing MySQL database named `jobportal`.

The APIs will support job seekers, recruiters, companies and administrators.

During the current frontend development phase, the application uses fictional sample data and browser-side interactions. These API endpoints are planned for future backend development.

## 2. Technology and API Design

| Component | Technology |
|---|---|
| Frontend | HTML, CSS, JavaScript |
| Backend | Python Django (Planned) |
| API Architecture | REST API (Planned) |
| Database | MySQL |
| Database Name | jobportal |
| API Data Format | JSON |
| API Testing Tool | Postman (Planned) |

## 3. API Naming Convention

The proposed API base path is:

`/api/`

Endpoints will use HTTP methods according to the operation.

| HTTP Method | Purpose |
|---|---|
| GET | Retrieve records |
| POST | Create new records |
| PUT | Replace or update records |
| PATCH | Partially update records |
| DELETE | Delete records |

All API endpoints in this document are proposed and have not yet been implemented.

## 4. User Authentication APIs

**Related database table:** `users`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| User Registration | POST | `/api/auth/register/` | Register a new user. |
| User Login | POST | `/api/auth/login/` | Authenticate an existing user. |
| User Logout | POST | `/api/auth/logout/` | End the authenticated session. |
| User Profile | GET | `/api/auth/profile/` | Retrieve the current user's profile. |
| Update Profile | PATCH | `/api/auth/profile/` | Update user profile information. |
| Password Reset | POST | `/api/auth/password-reset/` | Request a password reset. |

**Request example — User Registration:**

```json
{
  "name": "Rahul Sharma",
  "email": "rahul@example.com",
  "password": "ExamplePassword123",
  "role": "job_seeker"
}
```

The final request fields and allowed role values must be verified against the actual database schema and authentication design.

**Expected response example:**

```json
{
  "message": "Registration successful",
  "status": "success"
}
```

**Validation:**
- Required fields must be provided.
- Email format must be valid.
- Duplicate email addresses must be prevented.
- Passwords must be securely hashed.
- User roles must be validated.

**Permission:** Registration is public. Other authentication endpoints require appropriate authentication.

**Status:** Proposed.

## 5. Job Seeker APIs

**Related database tables:**
- `job_seekers`
- `candidate_skills`
- `resumes`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| List Job Seekers | GET | `/api/job-seekers/` | Retrieve job seeker records. |
| Job Seeker Details | GET | `/api/job-seekers/{id}/` | Retrieve a specific job seeker. |
| Create Job Seeker Profile | POST | `/api/job-seekers/` | Create a job seeker profile. |
| Update Job Seeker Profile | PATCH | `/api/job-seekers/{id}/` | Update profile details. |
| Delete Job Seeker Profile | DELETE | `/api/job-seekers/{id}/` | Delete a profile when permitted. |
| Manage Candidate Skills | GET/POST | `/api/candidate-skills/` | Retrieve or add candidate skills. |

**Request example — Candidate Profile:**

```json
{
  "name": "Rahul Sharma",
  "location": "Mumbai",
  "skills": ["Python", "JavaScript", "MySQL"]
}
```

This is an illustrative request. Final field names must match the verified database columns.

**Validation:**
- Required profile information must be checked.
- Skills must be valid.
- Users must only modify their permitted profiles.

**Permission:** Authenticated job seekers; administrators according to their permissions.

**Status:** Proposed.

## 6. Company and Recruiter APIs

**Related database tables:**
- `companies`
- `recruiters`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| List Companies | GET | `/api/companies/` | Retrieve company information. |
| Company Details | GET | `/api/companies/{id}/` | Retrieve a specific company. |
| Create Company | POST | `/api/companies/` | Register company information. |
| Update Company | PATCH | `/api/companies/{id}/` | Update company details. |
| List Recruiters | GET | `/api/recruiters/` | Retrieve recruiter records. |
| Recruiter Details | GET | `/api/recruiters/{id}/` | Retrieve recruiter information. |
| Create Recruiter | POST | `/api/recruiters/` | Create a recruiter profile. |
| Update Recruiter | PATCH | `/api/recruiters/{id}/` | Update recruiter details. |

**Validation:**
- Company information must be valid.
- Email and website formats must be checked.
- Recruiters must have permission to manage their associated company information.

**Permission:** Authenticated recruiters and administrators according to their permissions.

**Status:** Proposed.

## 7. Job Management APIs

**Related database tables:**
- `jobs`
- `categories`
- `companies`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| List Jobs | GET | `/api/jobs/` | Retrieve available job listings. |
| Job Details | GET | `/api/jobs/{id}/` | Retrieve details of a specific job. |
| Create Job | POST | `/api/jobs/` | Create a new job posting. |
| Update Job | PATCH | `/api/jobs/{id}/` | Update job information. |
| Delete Job | DELETE | `/api/jobs/{id}/` | Delete a job posting when permitted. |
| Search Jobs | GET | `/api/jobs/?search={keyword}` | Search jobs by keyword. |
| Filter Jobs | GET | `/api/jobs/?location={location}` | Filter jobs by location. |
| List Categories | GET | `/api/categories/` | Retrieve job categories. |
| Category Details | GET | `/api/categories/{id}/` | Retrieve a specific category. |

**Request example — Create Job:**

```json
{
  "title": "Frontend Developer",
  "location": "Mumbai",
  "employment_type": "Full-time",
  "description": "Frontend development role",
  "work_mode": "On-site"
}
```

The request is illustrative. Final field names, required values and company relationships must be mapped to the actual `jobs` and related table structures.

**Validation:**
- Job title and required information must be provided.
- Salary values must be valid where applicable.
- Application deadlines must be valid.
- Company and category references must exist.
- Only authorised recruiters may manage their job postings.

**Permission:** Public access for approved job listings; authenticated recruiters for job management; administrators for moderation.

**Status:** Proposed.

## 8. Job Application APIs

**Related database table:** `applications`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| List Applications | GET | `/api/applications/` | Retrieve permitted application records. |
| Application Details | GET | `/api/applications/{id}/` | Retrieve application details. |
| Submit Application | POST | `/api/applications/` | Apply for a job. |
| Update Application | PATCH | `/api/applications/{id}/` | Update permitted application information or status. |
| Withdraw Application | DELETE | `/api/applications/{id}/` | Withdraw an application where permitted. |

**Request example — Submit Application:**

```json
{
  "job_id": 1,
  "resume_id": 1
}
```

The identifiers are illustrative and must refer to valid records in the database.

**Validation:**
- The job must exist and accept applications.
- The applicant must be authenticated.
- Duplicate applications must be checked.
- The selected resume must belong to the applicant.

**Permission:** Job seekers can submit and view their applications. Recruiters can view applications for their jobs. Administrators can manage records according to permissions.

**Status:** Proposed.

## 9. Saved Jobs APIs

**Related database table:** `saved_jobs`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| List Saved Jobs | GET | `/api/saved-jobs/` | Retrieve saved jobs for the current user. |
| Save Job | POST | `/api/saved-jobs/` | Add a job to saved listings. |
| Remove Saved Job | DELETE | `/api/saved-jobs/{id}/` | Remove a saved job. |

**Request example:**

```json
{
  "job_id": 1
}
```

**Validation:**
- Job must exist.
- User must be authenticated.
- Duplicate saved entries should be prevented.

**Permission:** Authenticated job seekers.

**Status:** Proposed.

## 10. Resume Management APIs

**Related database table:** `resumes`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| List Resumes | GET | `/api/resumes/` | Retrieve a user's resumes. |
| Upload Resume | POST | `/api/resumes/` | Upload a resume file. |
| Resume Details | GET | `/api/resumes/{id}/` | Retrieve resume information. |
| Update Resume | PATCH | `/api/resumes/{id}/` | Update resume information. |
| Delete Resume | DELETE | `/api/resumes/{id}/` | Delete a resume when permitted. |

**Validation:**
- Only supported file formats should be accepted.
- File size must be restricted.
- Uploaded files must be stored securely.
- Users must only access their own resumes.

**Permission:** Authenticated job seekers.

**Status:** Proposed.

## 11. Assessment APIs

**Related database table:** `assessments`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| List Assessments | GET | `/api/assessments/` | Retrieve assessment records. |
| Assessment Details | GET | `/api/assessments/{id}/` | Retrieve assessment details. |
| Create Assessment | POST | `/api/assessments/` | Create an assessment where permitted. |
| Update Assessment | PATCH | `/api/assessments/{id}/` | Update assessment information. |
| Delete Assessment | DELETE | `/api/assessments/{id}/` | Delete an assessment when permitted. |

**Validation:**
- Assessment information must be valid.
- Related job or applicant references must exist where required.
- Only authorised users may create or update assessments.

**Status:** Proposed.

## 12. Interview APIs

**Related database table:** `interviews`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| List Interviews | GET | `/api/interviews/` | Retrieve permitted interview records. |
| Interview Details | GET | `/api/interviews/{id}/` | Retrieve interview details. |
| Schedule Interview | POST | `/api/interviews/` | Schedule an interview. |
| Update Interview | PATCH | `/api/interviews/{id}/` | Update interview information. |
| Cancel Interview | DELETE | `/api/interviews/{id}/` | Cancel an interview where permitted. |

**Validation:**
- Interview date and time must be valid.
- Related applicant and job records must exist.
- Only authorised recruiters may schedule interviews.

**Status:** Proposed.

## 13. Job Offer APIs

**Related database table:** `job_offers`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| List Job Offers | GET | `/api/job-offers/` | Retrieve permitted job offers. |
| Offer Details | GET | `/api/job-offers/{id}/` | Retrieve offer details. |
| Create Job Offer | POST | `/api/job-offers/` | Create a job offer. |
| Update Job Offer | PATCH | `/api/job-offers/{id}/` | Update offer information. |
| Delete Job Offer | DELETE | `/api/job-offers/{id}/` | Delete an offer when permitted. |

**Validation:**
- Related application and job records must exist where required.
- Offer information must be valid.
- Only authorised recruiters may create or update offers.

**Status:** Proposed.

## 14. Notification APIs

**Related database table:** `notifications`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| List Notifications | GET | `/api/notifications/` | Retrieve notifications for the current user. |
| Notification Details | GET | `/api/notifications/{id}/` | Retrieve a specific notification. |
| Mark as Read | PATCH | `/api/notifications/{id}/` | Update notification read status. |
| Delete Notification | DELETE | `/api/notifications/{id}/` | Delete a notification. |

**Validation:**
- Notification must exist.
- Users must only access their own notifications.
- Read status must use an allowed value.

**Permission:** Authenticated users.

**Status:** Proposed.

## 15. Administrator APIs

**Related database tables:**
- `users`
- `jobs`
- `companies`
- `applications`

| API Name | Method | Proposed Endpoint | Purpose |
|---|---|---|---|
| Admin Dashboard | GET | `/api/admin/dashboard/` | Retrieve platform summary statistics. |
| Manage Users | GET | `/api/admin/users/` | Retrieve user records. |
| Update User | PATCH | `/api/admin/users/{id}/` | Update permitted user information or status. |
| Delete User | DELETE | `/api/admin/users/{id}/` | Delete a user when authorised. |
| Manage Jobs | GET | `/api/admin/jobs/` | Retrieve job listings for moderation. |
| Update Job Status | PATCH | `/api/admin/jobs/{id}/` | Approve or reject a job listing. |

**Validation:**
- Only authorised administrators can access these endpoints.
- User and job records must exist.
- Administrative actions must be validated and recorded where appropriate.

**Status:** Proposed.

**Note:** The current database inventory does not include a dedicated reported-jobs table. The reported-jobs frontend currently uses sample data. Its permanent backend storage design must be decided before implementing this API functionality.

## 16. Database Views

The existing database contains three views:

| View Name | Intended Purpose |
|---|---|
| `vw_candidate_applications` | Candidate application information. |
| `vw_job_listings` | Job listing information. |
| `vw_recruitment_summary` | Recruitment summary information. |

Proposed read-only API endpoints may be designed for these views after their actual SQL definitions and permissions are verified.

**Status:** Planned — View definitions and API mapping not yet verified.

## 17. Standard API Responses

### 17.1 Successful Response

```json
{
  "status": "success",
  "message": "Request completed successfully",
  "data": {}
}
```

### 17.2 Validation Error

```json
{
  "status": "error",
  "message": "Invalid input",
  "errors": {
    "email": ["Enter a valid email address."]
  }
}
```

### 17.3 Not Found Error

```json
{
  "status": "error",
  "message": "Requested record not found"
}
```

### 17.4 Authentication Error

```json
{
  "status": "error",
  "message": "Authentication required"
}
```

These are proposed response formats. Actual response structures will be documented after Django API implementation.

## 18. HTTP Status Codes

| Status Code | Meaning |
|---|---|
| 200 | OK — Request completed successfully. |
| 201 | Created — New record created successfully. |
| 204 | No Content — Request completed without a response body. |
| 400 | Bad Request — Invalid request or input. |
| 401 | Unauthorized — Authentication required or invalid. |
| 403 | Forbidden — Insufficient permission. |
| 404 | Not Found — Requested record does not exist. |
| 409 | Conflict — Request conflicts with existing data. |
| 500 | Internal Server Error — Unexpected server error. |

## 19. Security and Permissions

The planned backend must implement:

- Secure user authentication.
- Role-based access control.
- Password hashing.
- Input validation.
- Permission checks for sensitive operations.
- Secure resume file handling.
- Protection against unauthorised database operations.
- Secure environment variable management.
- HTTPS for production deployment.

The frontend must never connect directly to MySQL. All database operations must pass through the Django backend APIs.

## 20. API Testing Plan

The APIs will be tested after Django backend development using Postman or an equivalent API testing tool.

Planned test scenarios include:

1. Successful user registration.
2. Login with valid credentials.
3. Login with invalid credentials.
4. Retrieve available job listings.
5. Search jobs by keyword and location.
6. Create and update job postings.
7. Submit a job application.
8. Save and remove jobs.
9. Upload and retrieve resumes.
10. Retrieve notifications and mark them as read.
11. Verify recruiter permissions.
12. Verify administrator permissions.
13. Test invalid input and missing records.
14. Test unauthorised API requests.

Actual request and response results will be added after implementation and testing.

## 21. API Implementation Status

| Module | API Status |
|---|---|
| Authentication | Proposed |
| Job Seekers | Proposed |
| Companies | Proposed |
| Recruiters | Proposed |
| Jobs | Proposed |
| Categories | Proposed |
| Applications | Proposed |
| Saved Jobs | Proposed |
| Resumes | Proposed |
| Assessments | Proposed |
| Interviews | Proposed |
| Job Offers | Proposed |
| Notifications | Proposed |
| Administration | Proposed |
| Database Views | Pending schema verification |

## 22. Future Backend Integration

The planned implementation sequence is:

1. Create the Django project and required applications.
2. Configure Django to connect securely to the existing MySQL database.
3. Verify the existing database tables and relationships.
4. Map Django models to the existing database structure.
5. Implement authentication and permissions.
6. Implement REST APIs according to this document.
7. Test APIs using Postman.
8. Connect the frontend to the APIs.
9. Replace frontend sample data with actual database records.
10. Perform complete full-stack testing.

---

**Document Status:** Proposed  
**API Implementation:** Not Started  
**Current Phase:** Frontend Development and Deployment  
**Planned Backend:** Python Django  
**Database:** MySQL — jobportal