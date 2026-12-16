# JobEntry – Deployment Documentation

## 1. Introduction

This document describes the deployment process for the JobEntry Job Portal Management System.

The project follows a frontend-first development approach. The frontend will be deployed on Vercel, while the planned Django backend and MySQL integration will be completed in a later development phase.

**Project Name:** JobEntry – Job Portal Management System  
**Frontend:** HTML, CSS, JavaScript  
**Current Development Server:** Flask  
**Planned Backend:** Python Django  
**Database:** MySQL  
**Frontend Hosting Platform:** Vercel  
**Source Code Repository:** GitHub

## 2. Deployment Objectives

The objectives of deployment are:

- Make the frontend application accessible through a public URL.
- Host the frontend using Vercel.
- Maintain the source code in a GitHub repository.
- Verify that deployed pages and frontend features work correctly.
- Share the deployed website URL with the instructor and project group.

## 3. Deployment Architecture

### Current Development Setup

The frontend pages are currently served through a Flask development server for local testing.

### Planned Deployment Setup

The frontend will be hosted on Vercel.

The Django backend and MySQL database will be integrated and deployed separately in a future phase.

**Important:** Vercel deployment of the frontend does not automatically deploy the Django backend or connect the application to MySQL.

## 4. Prerequisites

Before deployment, the following are required:

- Completed frontend project.
- Git installed on the system.
- GitHub account.
- Vercel account.
- Project source code.
- Internet connection.

## 5. Project Preparation

Before deploying:

1. Verify that all frontend pages are working.
2. Check navigation links between pages.
3. Test search and filtering.
4. Test saved jobs functionality.
5. Check profile and notification interactions.
6. Verify the responsive layout.
7. Remove test credentials and sensitive information.
8. Confirm that no database passwords or secret keys are committed to GitHub.

## 6. GitHub Repository Setup

GitHub will be used to store and manage the project source code.

### Step 1: Create a GitHub Repository

1. Log in to GitHub.
2. Select New Repository.
3. Enter the repository name:

`JobPortalWebsite`

4. Add a short project description.
5. Choose the appropriate repository visibility.
6. Create the repository.

### Step 2: Initialize Git

Open the project folder in VS Code and use the terminal.

```bash
git init
```

### Step 3: Add Project Files

```bash
git add .
```

### Step 4: Commit Changes

```bash
git commit -m "Initial JobEntry frontend project"
```

### Step 5: Connect GitHub Repository

Replace the example URL with the actual repository URL.

```bash
git remote add origin https://github.com/USERNAME/JobPortalWebsite.git
```

### Step 6: Push Project to GitHub

```bash
git branch -M main
git push -u origin main
```

After successful execution, the project source code will be available in the GitHub repository.

## 7. Vercel Deployment

Vercel will be used to host the frontend application.

### Step 1: Create a Vercel Account

1. Visit https://vercel.com/
2. Sign in using GitHub.
3. Authorise the required GitHub access.

### Step 2: Import the Project

1. Open the Vercel dashboard.
2. Select Add New Project.
3. Import the `JobPortalWebsite` GitHub repository.
4. Configure the project settings.

### Step 3: Configure Build Settings

The current project uses HTML, CSS, JavaScript templates served through Flask.

It is not a standard static HTML project because its pages contain Flask template expressions such as `url_for()`.

Before deployment, the frontend must be prepared for static hosting or adapted to a Vercel-compatible framework/runtime.

The deployment configuration must be based on the final prepared project structure.

Do not assume that the existing Flask development server will run on Vercel without additional configuration.

### Step 4: Deploy

1. Review the deployment configuration.
2. Select Deploy.
3. Wait for the deployment process to complete.
4. Open the generated deployment URL.

**Deployment Status:** Pending.

## 8. Post-Deployment Testing

After deployment, the following tests must be performed:

| Test Case | Expected Result | Status |
|---|---|---|
| Open homepage | Homepage loads successfully | Pending |
| Navigation links | Correct pages or sections open | Pending |
| Login page | Login interface loads | Pending |
| Registration page | Registration interface loads | Pending |
| Job search | Search works as expected | Pending |
| Job filters | Filters display matching jobs | Pending |
| Saved jobs | Save and remove interactions work | Pending |
| Job seeker dashboard | Dashboard loads | Pending |
| Recruiter dashboard | Dashboard loads | Pending |
| Admin dashboard | Dashboard loads | Pending |
| Responsive layout | Pages display correctly on different screens | Pending |

The test statuses will be updated after testing the live website.

## 9. Deployment URL

**GitHub Repository URL:** To be added after repository creation.

**Vercel Deployment URL:** To be added after successful deployment.

**Deployment Date:** To be updated after deployment.

## 10. Sharing the Deployment Link

After successful deployment:

1. Copy the actual Vercel deployment URL.
2. Open WhatsApp.
3. Open the instructor or project group conversation.
4. Share the deployment URL.
5. Verify that the link opens successfully.

Only the actual working deployment URL should be shared.

## 11. Future Backend Deployment

The current deployment phase covers the frontend only.

The following activities are planned for the backend phase:

1. Develop the backend using Python Django.
2. Configure the existing MySQL database.
3. Implement REST APIs.
4. Deploy the Django backend on a suitable hosting platform.
5. Configure secure frontend-to-backend communication.
6. Replace sample data with database records.
7. Perform full-stack testing.

The backend deployment platform will be selected during the backend development phase.

## 12. Deployment Status

| Component | Status |
|---|---|
| Frontend development | Implemented |
| Local frontend testing | In Progress / To be finalised |
| GitHub repository | Pending |
| Vercel configuration | Pending |
| Vercel frontend deployment | Pending |
| Live website testing | Pending |
| WhatsApp link sharing | Pending |
| Django backend | Planned |
| MySQL backend integration | Planned |
| Full-stack deployment | Planned |

---

**Document Status:** Deployment Preparation  
**Current Phase:** Frontend Development and Deployment  
**Hosting Platform:** Vercel  
**Backend Integration:** Planned