# Database Analysis – Job Portal Management System

## 1. Introduction

The Job Portal Management System uses a MySQL relational database named `jobportal`.

The database stores information related to users, job seekers, recruiters, companies, job listings, applications, resumes, saved jobs, assessments, interviews, job offers, notifications, and job categories.

The database structure was analysed using the MySQL database structure export dated **16 December 2026**.

**Database name:** `jobportal`  
**Database management system:** MySQL 8.0.46  
**Storage engine:** InnoDB  
**Character set:** utf8mb4  
**Collation:** utf8mb4_0900_ai_ci

## 2. Database Inventory

The exported database structure contains 14 tables.

| No. | Table Name | Purpose |
|---|---|---|
| 1 | users | Stores user account information and roles. |
| 2 | job_seekers | Stores job seeker profile information. |
| 3 | recruiters | Stores recruiter profile information. |
| 4 | companies | Stores company details. |
| 5 | jobs | Stores job vacancy information. |
| 6 | categories | Stores job categories and their hierarchy. |
| 7 | applications | Stores job application records. |
| 8 | resumes | Stores resume information and file paths. |
| 9 | candidate_skills | Stores skills and proficiency details of candidates. |
| 10 | saved_jobs | Stores jobs saved by job seekers. |
| 11 | notifications | Stores user notifications. |
| 12 | assessments | Stores job-related assessment information. |
| 13 | interviews | Stores interview schedules and feedback. |
| 14 | job_offers | Stores job offer details. |

**Total tables: 14**

## 3. Detailed Table Structure

The following structures are based on the exported SQL definitions.

### 3.1 users

**Purpose:** Stores account information for job seekers, recruiters, and administrators.

| Column | Data Type | Constraint |
|---|---|---|
| user_id | INT | Primary Key, NOT NULL |
| username | VARCHAR(50) | NULL allowed |
| email | VARCHAR(100) | NULL allowed |
| password | VARCHAR(255) | NULL allowed |
| phone | VARCHAR(15) | NULL allowed |
| role | VARCHAR(20) | NULL allowed |
| profile_image | VARCHAR(255) | NULL allowed |
| status | VARCHAR(20) | NULL allowed |
| created_at | DATETIME | NULL allowed |

### 3.2 job_seekers

**Purpose:** Stores personal and professional profile details of job seekers.

| Column | Data Type | Constraint |
|---|---|---|
| seeker_id | INT | Primary Key, NOT NULL |
| user_id | INT | Foreign Key |
| first_name | VARCHAR(50) | NULL allowed |
| last_name | VARCHAR(50) | NULL allowed |
| date_of_birth | DATE | NULL allowed |
| gender | VARCHAR(15) | NULL allowed |
| address | VARCHAR(255) | NULL allowed |
| experience_years | INT | NULL allowed |
| qualification | VARCHAR(100) | NULL allowed |

**Foreign Key:** `user_id` references `users(user_id)`.

### 3.3 recruiters

**Purpose:** Stores recruiter information and their association with companies.

| Column | Data Type | Constraint |
|---|---|---|
| recruiter_id | INT | Primary Key, NOT NULL |
| user_id | INT | Foreign Key |
| company_id | INT | Foreign Key |
| first_name | VARCHAR(50) | NULL allowed |
| last_name | VARCHAR(50) | NULL allowed |
| designation | VARCHAR(100) | NULL allowed |
| phone | VARCHAR(15) | NULL allowed |
| email | VARCHAR(50) | NULL allowed |
| experience_years | INT | NULL allowed |
| linkedin_profile | VARCHAR(255) | NULL allowed |
| hiring_specialization | VARCHAR(100) | NULL allowed |
| created_at | DATETIME | NULL allowed |

**Foreign Keys:**
- `user_id` references `users(user_id)`.
- `company_id` references `companies(company_id)`.

### 3.4 companies

**Purpose:** Stores company details associated with job postings and recruiters.

| Column | Data Type | Constraint |
|---|---|---|
| company_id | INT | Primary Key, NOT NULL |
| company_name | VARCHAR(100) | NULL allowed |
| email | VARCHAR(100) | NULL allowed |
| phone | VARCHAR(15) | NULL allowed |
| website | VARCHAR(150) | NULL allowed |
| industry | VARCHAR(100) | NULL allowed |
| company_size | VARCHAR(50) | NULL allowed |
| address | VARCHAR(255) | NULL allowed |
| company_description | TEXT | NULL allowed |
| created_at | DATETIME | NULL allowed |

### 3.5 jobs

**Purpose:** Stores job vacancies posted by companies and recruiters.

| Column | Data Type | Constraint |
|---|---|---|
| job_id | INT | Primary Key, NOT NULL |
| company_id | INT | Foreign Key |
| recruiter_id | INT | Foreign Key |
| category_id | INT | Foreign Key |
| job_title | VARCHAR(100) | NULL allowed |
| job_description | TEXT | NULL allowed |
| location | VARCHAR(100) | NULL allowed |
| salary | DECIMAL(10,2) | NULL allowed |
| job_type | VARCHAR(50) | NULL allowed |

**Foreign Keys:**
- `company_id` references `companies(company_id)`.
- `recruiter_id` references `recruiters(recruiter_id)`.
- `category_id` references `categories(category_id)`.

### 3.6 categories

**Purpose:** Stores job categories and supports parent-child category relationships.

| Column | Data Type | Constraint |
|---|---|---|
| category_id | INT | Primary Key, NOT NULL |
| category_name | VARCHAR(100) | NULL allowed |
| description | TEXT | NULL allowed |
| parent_category_id | INT | Self-referencing Foreign Key |
| category_image | VARCHAR(255) | NULL allowed |
| status | VARCHAR(20) | NULL allowed |
| created_by | INT | Foreign Key |
| created_at | DATETIME | NULL allowed |
| updated_at | DATETIME | NULL allowed |

**Foreign Keys:**
- `parent_category_id` references `categories(category_id)`.
- `created_by` references `users(user_id)`.

### 3.7 applications

**Purpose:** Stores job applications submitted by job seekers.

| Column | Data Type | Constraint |
|---|---|---|
| application_id | INT | Primary Key, NOT NULL |
| job_id | INT | Foreign Key |
| seeker_id | INT | Foreign Key |
| resume_id | INT | Foreign Key |
| cover_letter | TEXT | NULL allowed |
| application_status | VARCHAR(30) | NULL allowed |
| applied_at | DATETIME | NULL allowed |
| updated_at | DATETIME | NULL allowed |
| recruiter_notes | TEXT | NULL allowed |

**Foreign Keys:**
- `job_id` references `jobs(job_id)`.
- `seeker_id` references `job_seekers(seeker_id)`.
- `resume_id` references `resumes(resume_id)`.

### 3.8 resumes

**Purpose:** Stores resume details, file locations, and candidate experience and education information.

| Column | Data Type | Constraint |
|---|---|---|
| resume_id | INT | Primary Key, NOT NULL |
| seeker_id | INT | Foreign Key |
| resume_title | VARCHAR(100) | NULL allowed |
| file_path | VARCHAR(255) | NULL allowed |
| summary | TEXT | NULL allowed |
| experience | TEXT | NULL allowed |
| education | TEXT | NULL allowed |
| is_default | TINYINT(1) | NULL allowed |
| uploaded_at | DATETIME | NULL allowed |

**Foreign Key:** `seeker_id` references `job_seekers(seeker_id)`.

### 3.9 candidate_skills

**Purpose:** Stores the skills, proficiency levels, experience, and certifications of job seekers.

| Column | Data Type | Constraint |
|---|---|---|
| skill_id | INT | Primary Key, NOT NULL |
| seeker_id | INT | Foreign Key |
| skill_name | VARCHAR(100) | NULL allowed |
| proficiency_level | VARCHAR(50) | NULL allowed |
| years_experience | INT | NULL allowed |
| certification | VARCHAR(100) | NULL allowed |
| last_used | DATE | NULL allowed |
| verified | TINYINT(1) | NULL allowed |
| created_at | DATETIME | NULL allowed |

**Foreign Key:** `seeker_id` references `job_seekers(seeker_id)`.

### 3.10 saved_jobs

**Purpose:** Stores jobs saved by job seekers for future reference.

| Column | Data Type | Constraint |
|---|---|---|
| saved_job_id | INT | Primary Key, NOT NULL |
| seeker_id | INT | Foreign Key |
| job_id | INT | Foreign Key |
| saved_at | DATETIME | NULL allowed |
| reminder_date | DATE | NULL allowed |
| notes | TEXT | NULL allowed |
| is_active | TINYINT(1) | NULL allowed |
| created_at | DATETIME | NULL allowed |
| updated_at | DATETIME | NULL allowed |

**Foreign Keys:**
- `seeker_id` references `job_seekers(seeker_id)`.
- `job_id` references `jobs(job_id)`.

### 3.11 notifications

**Purpose:** Stores notifications sent to users, including read/unread status.

| Column | Data Type | Constraint |
|---|---|---|
| notification_id | INT | Primary Key, NOT NULL |
| user_id | INT | Foreign Key |
| title | VARCHAR(150) | NULL allowed |
| message | TEXT | NULL allowed |
| notification_type | VARCHAR(50) | NULL allowed |
| is_read | TINYINT(1) | NULL allowed |
| related_id | INT | NULL allowed |
| created_at | DATETIME | NULL allowed |
| read_at | DATETIME | NULL allowed |

**Foreign Key:** `user_id` references `users(user_id)`.

### 3.12 assessments

**Purpose:** Stores assessment information associated with job vacancies.

| Column | Data Type | Constraint |
|---|---|---|
| assessment_id | INT | Primary Key, NOT NULL |
| job_id | INT | Foreign Key |
| assessment_title | VARCHAR(100) | NULL allowed |
| description | TEXT | NULL allowed |
| assessment_type | VARCHAR(50) | NULL allowed |
| total_marks | INT | NULL allowed |
| passing_marks | INT | NULL allowed |
| duration_minutes | INT | NULL allowed |
| created_at | DATETIME | NULL allowed |

**Foreign Key:** `job_id` references `jobs(job_id)`.

### 3.13 interviews

**Purpose:** Stores interview schedules, modes, meeting links, and feedback.

| Column | Data Type | Constraint |
|---|---|---|
| interview_id | INT | Primary Key, NOT NULL |
| application_id | INT | Foreign Key |
| recruiter_id | INT | Foreign Key |
| interview_date | DATETIME | NULL allowed |
| interview_type | VARCHAR(50) | NULL allowed |
| interview_mode | VARCHAR(30) | NULL allowed |
| meeting_link | VARCHAR(255) | NULL allowed |
| interview_status | VARCHAR(30) | NULL allowed |
| feedback | TEXT | NULL allowed |

**Foreign Keys:**
- `application_id` references `applications(application_id)`.
- `recruiter_id` references `recruiters(recruiter_id)`.

### 3.14 job_offers

**Purpose:** Stores job offers made to candidates after the recruitment process.

| Column | Data Type | Constraint |
|---|---|---|
| offer_id | INT | Primary Key, NOT NULL |
| application_id | INT | Foreign Key |
| company_id | INT | Foreign Key |
| recruiter_id | INT | Foreign Key |
| offered_salary | DECIMAL(10,2) | NULL allowed |
| joining_date | DATE | NULL allowed |
| offer_expiry_date | DATE | NULL allowed |
| offer_status | VARCHAR(30) | NULL allowed |
| created_at | DATETIME | NULL allowed |

**Foreign Keys:**
- `application_id` references `applications(application_id)`.
- `company_id` references `companies(company_id)`.
- `recruiter_id` references `recruiters(recruiter_id)`.

## 4. Primary Key and Foreign Key Relationships

Every table has a primary key.

The exported SQL structure contains 22 foreign-key constraints.

| No. | Child Table | Foreign Key Column | Referenced Table | Referenced Column |
|---|---|---|---|---|
| 1 | applications | job_id | jobs | job_id |
| 2 | applications | seeker_id | job_seekers | seeker_id |
| 3 | applications | resume_id | resumes | resume_id |
| 4 | assessments | job_id | jobs | job_id |
| 5 | candidate_skills | seeker_id | job_seekers | seeker_id |
| 6 | categories | parent_category_id | categories | category_id |
| 7 | categories | created_by | users | user_id |
| 8 | interviews | application_id | applications | application_id |
| 9 | interviews | recruiter_id | recruiters | recruiter_id |
| 10 | job_offers | application_id | applications | application_id |
| 11 | job_offers | company_id | companies | company_id |
| 12 | job_offers | recruiter_id | recruiters | recruiter_id |
| 13 | job_seekers | user_id | users | user_id |
| 14 | jobs | company_id | companies | company_id |
| 15 | jobs | recruiter_id | recruiters | recruiter_id |
| 16 | jobs | category_id | categories | category_id |
| 17 | notifications | user_id | users | user_id |
| 18 | recruiters | user_id | users | user_id |
| 19 | recruiters | company_id | companies | company_id |
| 20 | resumes | seeker_id | job_seekers | seeker_id |
| 21 | saved_jobs | seeker_id | job_seekers | seeker_id |
| 22 | saved_jobs | job_id | jobs | job_id |

## 5. Main Database Relationships

The database supports the following relationships:

1. One user account can be associated with a job seeker profile.
2. One user account can be associated with a recruiter profile.
3. A company can have multiple recruiters.
4. A company can have multiple job listings.
5. A recruiter can post multiple jobs.
6. A job category can contain subcategories.
7. A job seeker can have multiple skills.
8. A job seeker can maintain multiple resumes.
9. A job seeker can submit applications for jobs.
10. A job seeker can save multiple jobs.
11. A job can have multiple applications.
12. A job can have associated assessments.
13. An application can have associated interviews.
14. A recruiter can conduct multiple interviews.
15. An application can have associated job offer records.
16. A user can receive multiple notifications.

These relationships are enforced through foreign-key constraints in MySQL.

## 6. Database Indexes

The exported structure includes additional indexes to support database operations.

Examples include:

- `idx_application_status` on `applications.application_status`.
- `idx_interview_date` on `interviews.interview_date`.
- `idx_job_location` on `jobs.location`.
- `idx_job_salary` on `jobs.salary`.
- `idx_skill_name` on `candidate_skills.skill_name`.
- `idx_notification_read` on `notifications.user_id` and `notifications.is_read`.

Primary keys and foreign-key columns also have indexes as shown in the exported SQL structure.

## 7. Database Design Observations

The following observations are based on the exported table definitions.

### 7.1 Primary Keys

All 14 tables have a primary key.

### 7.2 Auto Increment

The exported definitions do not contain `AUTO_INCREMENT` on the primary-key columns. Therefore, ID generation must be handled by the application or addressed through a future database schema change.

### 7.3 Nullable Columns

Most non-primary-key columns allow NULL values. This should be reviewed when implementing validation and business rules.

### 7.4 Unique Constraints

No explicit UNIQUE constraints are present in the exported table definitions. For example, email uniqueness is not enforced by a unique index in this export.

### 7.5 Role and Status Fields

Fields such as `role`, `status`, `application_status`, and `offer_status` use VARCHAR data types. Valid values should be defined and validated consistently in the application.

### 7.6 Password Security

The `users.password` column is defined as VARCHAR(255). The application must store securely hashed passwords, never plain-text passwords.

### 7.7 Reported Jobs

The exported database contains no dedicated reported-jobs table. The reported-jobs functionality currently shown in the frontend uses sample data. A suitable database design must be planned before implementing persistent reported-job records.

## 8. Database Views

The earlier database inventory identified the following three views:

1. `vw_candidate_applications`
2. `vw_job_listings`
3. `vw_recruitment_summary`

However, the SQL export analysed for this document contains table definitions only and does not include the CREATE VIEW statements.

Therefore, the view definitions, selected columns, joins, and calculations have not been verified in this analysis.

**Status:** View names identified; definitions pending verification.

## 9. Database Integration Plan

The project is currently following a frontend-first development approach.

The existing MySQL database will be integrated during the backend development phase.

The planned backend stack is:

- Python
- Django
- Django REST Framework
- MySQL

The planned integration process is:

1. Configure Django to connect to the existing `jobportal` database.
2. Inspect and verify the existing database schema.
3. Map Django models to the existing database tables.
4. Implement REST API endpoints.
5. Add authentication and role-based access control.
6. Connect job seeker, recruiter, and administrator pages to the APIs.
7. Replace frontend sample data and localStorage-based operations with database-backed operations.
8. Test the complete application.

The frontend must communicate with the database through the backend APIs. Browser-side JavaScript must not connect directly to MySQL.

## 10. Implementation Status

| Component | Current Status |
|---|---|
| MySQL database structure | Implemented |
| 14 database tables | Implemented |
| Primary keys | Implemented |
| Foreign-key relationships | Implemented |
| Database structure analysis | In Progress |
| Frontend pages | Implemented |
| Frontend sample data | Implemented |
| Django backend | Planned |
| Django models and database mapping | Planned |
| REST API development | Planned |
| Authentication integration | Planned |
| Frontend and database integration | Planned |
| Complete full-stack testing | Planned |

## 11. Conclusion

The `jobportal` database provides the core relational structure required for a Job Portal Management System. It contains 14 tables covering user accounts, job seeker profiles, recruiter profiles, companies, job listings, applications, resumes, saved jobs, skills, notifications, assessments, interviews, and job offers.

The database uses primary keys and foreign-key relationships to maintain connections between related records.

The current project phase focuses on frontend development and deployment. Django backend development and MySQL integration will be completed in the next phase using the existing database structure.

**Document Status:** Prepared from the exported MySQL table structure dated 16 December 2026.