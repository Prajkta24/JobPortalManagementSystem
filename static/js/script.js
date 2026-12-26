/*
 * JobEntry home page behaviour.
 *
 * Job cards, categories, companies and saved jobs are loaded from the Django
 * REST API through static/js/api.js. No browser-only sample records are used.
 */

(function () {
    'use strict';

    var state = {
        user: null,
        jobs: [],
        jobById: new Map(),
        selectedJob: null,
        savedJobs: [],
        savedIds: new Set(),
        categoryId: null,
        companyFilter: null
    };

    function byId(id) {
        return document.getElementById(id);
    }

    function escapeHtml(value) {
        return String(value === undefined || value === null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function formatMoney(value) {
        var number = Number(value || 0);
        return '₹' + number.toLocaleString('en-IN');
    }

    function salaryPeriod(job) {
        var period = String(job.salary_period || '').toLowerCase();

        if (period.indexOf('year') !== -1 || period.indexOf('annual') !== -1) {
            return '/year';
        }
        if (period.indexOf('stipend') !== -1) {
            return ' stipend';
        }
        if (period.indexOf('month') !== -1) {
            return '/month';
        }
        if (period.indexOf('week') !== -1) {
            return '/week';
        }

        return job.salary_period ? '/' + job.salary_period : '/month';
    }

    function formatSalary(job) {
        if (job.min_salary || job.max_salary) {
            var min = job.min_salary ? formatMoney(job.min_salary) : '';
            var max = job.max_salary ? formatMoney(job.max_salary) : '';

            if (min && max && min !== max) {
                return min + ' - ' + max + salaryPeriod(job);
            }

            return (min || max) + salaryPeriod(job);
        }

        return job.salary ? String(job.salary) : 'Salary not specified';
    }

    function logoInitial(name) {
        var text = String(name || '?').trim();
        return text ? text.charAt(0).toUpperCase() : '?';
    }

    var LOGO_VARIANTS = ['', 'blue', 'orange', 'purple', 'green', 'dark'];

    function logoVariant(index) {
        return LOGO_VARIANTS[index % LOGO_VARIANTS.length];
    }

    var FEATURED_LOGO_VARIANTS = [
        'google-logo',
        'microsoft-logo',
        'amazon-logo',
        'tcs-logo',
        'infosys-logo',
        'deloitte-logo'
    ];

    function splitLines(value) {
        if (!value) return [];

        return String(value)
            .split(/\r?\n|[•;]/)
            .map(function (line) { return line.trim(); })
            .filter(Boolean);
    }

    function fillList(element, value) {
        if (!element) return;

        element.innerHTML = '';
        var lines = splitLines(value);

        if (!lines.length) {
            var placeholder = document.createElement('li');
            placeholder.textContent = 'Not specified';
            element.appendChild(placeholder);
            return;
        }

        lines.forEach(function (line) {
            var item = document.createElement('li');
            item.textContent = line;
            element.appendChild(item);
        });
    }

    function gridMessage(text) {
        var message = document.createElement('div');
        message.className = 'saved-empty';
        message.textContent = text;
        return message;
    }

    function getSelectedValues(groupName) {
        var target = String(groupName).trim().toLowerCase();
        var groups = document.querySelectorAll('.filter-group');
        var values = [];

        groups.forEach(function (group) {
            var heading = group.querySelector('h4');
            if (!heading || heading.textContent.trim().toLowerCase() !== target) return;

            group.querySelectorAll('input[type="checkbox"]:checked').forEach(function (input) {
                values.push(input.parentElement.textContent.trim());
            });
        });

        return values;
    }

    function getSelectedFilters() {
        return {
            location: document.querySelector('.filter-sidebar input[type="text"]')
                ? document.querySelector('.filter-sidebar input[type="text"]').value.trim()
                : '',
            'work mode': getSelectedValues('Work Mode'),
            'job type': getSelectedValues('Job Type'),
            'salary range': getSelectedValues('Salary Range'),
            'job function': getSelectedValues('Job Function')
        };
    }

    function buildSalaryParams(ranges) {
        var min = null;
        var max = null;

        ranges.forEach(function (range) {
            if (range.indexOf('10,000') !== -1 && range.indexOf('20,000') !== -1) {
                min = min === null ? 10000 : Math.min(min, 10000);
                max = max === null ? 20000 : Math.max(max, 20000);
            } else if (range.indexOf('20,000') !== -1 && range.indexOf('40,000') !== -1) {
                min = min === null ? 20000 : Math.min(min, 20000);
                max = max === null ? 40000 : Math.max(max, 40000);
            } else if (range.indexOf('40,000') !== -1 && range.indexOf('60,000') !== -1) {
                min = min === null ? 40000 : Math.min(min, 40000);
                max = max === null ? 60000 : Math.max(max, 60000);
            } else if (range.indexOf('60,000+') !== -1) {
                min = min === null ? 60000 : Math.min(min, 60000);
            }
        });

        return { min_salary: min, max_salary: max };
    }

    function jobFunctionMatches(job) {
        var selected = getSelectedValues('Job Function');
        if (!selected.length) return true;

        var title = String(job.job_title || '').toLowerCase();

        return selected.some(function (label) {
            var value = label.toLowerCase();

            if (value.indexOf('frontend') !== -1) return title.indexOf('frontend') !== -1;
            if (value.indexOf('backend') !== -1) return title.indexOf('backend') !== -1;
            if (value.indexOf('full stack') !== -1) return title.indexOf('full stack') !== -1;
            if (value.indexOf('ui/ux') !== -1 || value.indexOf('design') !== -1) {
                return title.indexOf('ui/ux') !== -1 || title.indexOf('design') !== -1;
            }
            if (value.indexOf('data analyst') !== -1) return title.indexOf('data analyst') !== -1;

            return title.indexOf(value) !== -1;
        });
    }

    function createJobCard(job, index) {
        var card = document.createElement('article');
        var jobId = job.job_id;
        var isSaved = state.savedIds.has(jobId);
        var company = job.company_name || 'Company not specified';
        var tags = [job.job_type, job.work_mode].filter(Boolean);

        card.className = 'job-card';
        card.dataset.jobId = jobId;

        card.innerHTML =
            '<div class="job-card-top">' +
                '<div class="company-logo ' + escapeHtml(logoVariant(index)) + '">' +
                    escapeHtml(logoInitial(company)) +
                '</div>' +
                '<button type="button" class="save-btn' + (isSaved ? ' saved' : '') + '">' +
                    (isSaved ? '♥' : '♡') +
                '</button>' +
            '</div>' +
            '<h3>' + escapeHtml(job.job_title || 'Untitled Job') + '</h3>' +
            '<p class="company-name">' + escapeHtml(company) + '</p>' +
            '<div class="job-tags">' +
                tags.map(function (tag) {
                    return '<span>' + escapeHtml(tag) + '</span>';
                }).join('') +
            '</div>' +
            '<div class="job-card-bottom">' +
                '<div>' +
                    '<strong>' + escapeHtml(formatSalary(job)) + '</strong>' +
                    '<p>' + escapeHtml(job.location || 'Location not specified') + '</p>' +
                '</div>' +
                '<button type="button" class="details-btn">Details</button>' +
            '</div>';

        card.querySelector('.save-btn').addEventListener('click', function () {
            toggleSave(card.querySelector('.save-btn'));
        });

        card.querySelector('.details-btn').addEventListener('click', function () {
            showJob(job);
        });

        return card;
    }

    function resetJobDetailPanel() {
        state.selectedJob = null;

        var logo = byId('detailLogo');
        if (logo) {
            logo.className = 'company-logo detail-logo';
            logo.textContent = '?';
        }

        if (byId('detailTitle')) byId('detailTitle').textContent = 'Select a job';
        if (byId('detailCompany')) byId('detailCompany').textContent = 'Choose a listing to view details';
        if (byId('detailLocation')) byId('detailLocation').textContent = '—';
        if (byId('detailJobType')) byId('detailJobType').textContent = '—';
        if (byId('detailSalary')) byId('detailSalary').textContent = '—';
        if (byId('detailDescription')) {
            byId('detailDescription').textContent = 'Select a job to see its description.';
        }

        if (byId('detailResponsibilities')) byId('detailResponsibilities').innerHTML = '';
        if (byId('detailRequirements')) byId('detailRequirements').innerHTML = '';

        var applyButton = byId('applyJobBtn');
        if (applyButton) {
            applyButton.disabled = true;
            applyButton.textContent = 'Apply Now →';
        }

        JobEntryUI.clearMessage(byId('applyMessage'));
    }

    function renderJobs(jobs) {
        var grid = byId('jobGrid');
        if (!grid) return;

        grid.innerHTML = '';
        state.jobs = jobs;
        state.jobById = new Map(jobs.map(function (job) { return [job.job_id, job]; }));

        if (!jobs.length) {
            grid.appendChild(gridMessage('No approved jobs found for the selected filters.'));
            resetJobDetailPanel();
            return;
        }

        jobs.forEach(function (job, index) {
            grid.appendChild(createJobCard(job, index));
        });

        if (!state.selectedJob || !state.jobById.has(state.selectedJob.job_id)) {
            showJob(jobs[0]);
        }
    }

    async function fetchJobs(params) {
        var grid = byId('jobGrid');
        if (grid) {
            grid.innerHTML = '';
            grid.appendChild(gridMessage('Loading approved jobs...'));
        }

        JobEntryUI.clearMessage(byId('jobsMessage'));

        try {
            var data = await JobEntryAPI.get('/jobs/', {
                params: Object.assign({ page_size: 100 }, params || {})
            });
            var jobs = (data && data.results ? data.results : data) || [];

            renderJobs(jobs.filter(jobFunctionMatches));
        } catch (error) {
            if (grid) {
                grid.innerHTML = '';
                grid.appendChild(gridMessage(JobEntryAPI.getErrorMessage(error)));
            }
        }
    }

    async function searchJobs() {
        var filters = getSelectedFilters();
        var searchInput = byId('jobSearch');
        var heroLocation = byId('heroLocation');
        var salary = buildSalaryParams(filters['salary range']);

        var params = {
            search: searchInput ? searchInput.value.trim() : '',
            location: (heroLocation && heroLocation.value.trim()) || filters.location,
            job_type: filters['job type'].join(','),
            work_mode: filters['work mode'].join(','),
            min_salary: salary.min_salary,
            max_salary: salary.max_salary,
            category: state.categoryId,
            company: state.companyFilter
        };

        await fetchJobs(params);
    }

    function resetFilters() {
        document.querySelectorAll('.filter-sidebar input[type="checkbox"]').forEach(function (input) {
            input.checked = false;
        });

        var searchInput = byId('jobSearch');
        var heroLocation = byId('heroLocation');
        var sidebarLocation = document.querySelector('.filter-sidebar input[type="text"]');

        if (searchInput) searchInput.value = '';
        if (heroLocation) heroLocation.value = '';
        if (sidebarLocation) sidebarLocation.value = '';

        state.categoryId = null;
        state.companyFilter = null;

        searchJobs();
    }

    function showJob(job) {
        if (!job) return;

        state.selectedJob = job;

        var logo = byId('detailLogo');
        if (logo) {
            logo.className = 'company-logo detail-logo ' + logoVariant(0);
            logo.textContent = logoInitial(job.company_name);
        }

        if (byId('detailTitle')) byId('detailTitle').textContent = job.job_title || 'Untitled Job';
        if (byId('detailCompany')) byId('detailCompany').textContent = job.company_name || 'Company not specified';
        if (byId('detailLocation')) byId('detailLocation').textContent = job.location || '—';
        if (byId('detailJobType')) byId('detailJobType').textContent = job.job_type || '—';
        if (byId('detailSalary')) byId('detailSalary').textContent = formatSalary(job);
        if (byId('detailDescription')) {
            byId('detailDescription').textContent = job.job_description || 'No description provided.';
        }

        fillList(byId('detailResponsibilities'), job.requirements || job.job_description);
        fillList(byId('detailRequirements'), job.required_skills);

        var applyButton = byId('applyJobBtn');
        if (applyButton) {
            applyButton.disabled = false;
            applyButton.textContent = 'Apply Now →';
        }

        var reportToggle = byId('openReportBtn');
        if (reportToggle) {
            reportToggle.disabled = false;
        }

        var reportBox = byId('reportBox');
        if (reportBox) {
            reportBox.style.display = 'none';
        }

        var reportReason = byId('reportReason');
        var reportDetails = byId('reportDetails');
        if (reportReason) reportReason.value = '';
        if (reportDetails) reportDetails.value = '';

        JobEntryUI.clearMessage(byId('applyMessage'));
    }

    async function applyToSelectedJob() {
        if (!state.selectedJob) return;

        if (!JobEntryAuth.getAccessToken()) {
            JobEntryAuth.redirectToLogin();
            return;
        }

        var button = byId('applyJobBtn');
        var message = byId('applyMessage');

        if (!JobEntryAuth.hasRole(state.user, 'job_seeker')) {
            JobEntryUI.showMessage(message, 'Please log in with a Job Seeker account to apply for jobs.', 'error');
            return;
        }

        JobEntryUI.clearMessage(message);
        JobEntryUI.setLoading(button, true, 'Applying...');

        try {
            await JobEntryAPI.post('/applications/', { job: state.selectedJob.job_id });
            JobEntryUI.showMessage(message, 'Application submitted successfully.', 'success');
            if (button) {
                button.textContent = 'Applied';
                button.disabled = true;
            }
        } catch (error) {
            JobEntryUI.showMessage(message, JobEntryAPI.getErrorMessage(error), 'error');
            JobEntryUI.setLoading(button, false);
        }
    }

    async function loadSavedJobs() {
        state.savedJobs = [];
        state.savedIds = new Set();

        if (!JobEntryAuth.getAccessToken() || !JobEntryAuth.hasRole(state.user, 'job_seeker')) {
            renderSavedJobs();
            return;
        }

        try {
            var data = await JobEntryAPI.get('/saved-jobs/', { params: { page_size: 100 } });
            state.savedJobs = (data && data.results ? data.results : data) || [];
            state.savedIds = new Set(state.savedJobs.map(function (saved) { return saved.job; }));
        } catch (error) {
            state.savedJobs = [];
        }

        renderSavedJobs();

        document.querySelectorAll('#jobGrid .job-card').forEach(function (card) {
            var jobId = Number(card.dataset.jobId);
            var button = card.querySelector('.save-btn');
            if (!button) return;

            var isSaved = state.savedIds.has(jobId);
            button.classList.toggle('saved', isSaved);
            button.innerHTML = isSaved ? '♥' : '♡';
        });
    }

    function renderSavedJobs() {
        var grid = byId('savedJobsGrid');
        var count = byId('savedJobsCount');
        if (!grid || !count) return;

        grid.innerHTML = '';
        count.textContent = state.savedJobs.length + ' saved';

        if (!state.savedJobs.length) {
            grid.appendChild(gridMessage("You haven't saved any jobs yet. Click the heart on a job to save it here."));
            return;
        }

        state.savedJobs.forEach(function (saved) {
            var job = saved.job_details || {};
            var company = job.company_name || 'Company not specified';
            var tags = [job.job_type, job.work_mode].filter(Boolean);

            var card = document.createElement('article');
            card.className = 'saved-job-card';

            var heading = document.createElement('h3');
            heading.textContent = job.job_title || 'Untitled Job';

            var companyText = document.createElement('p');
            companyText.className = 'saved-company';
            companyText.textContent = company;

            var meta = document.createElement('div');
            meta.className = 'saved-job-meta';
            [formatSalary(job), job.location || 'Location not specified'].concat(tags).forEach(function (item) {
                var span = document.createElement('span');
                span.textContent = item;
                meta.appendChild(span);
            });

            var actions = document.createElement('div');
            actions.className = 'saved-job-actions';

            var viewButton = document.createElement('button');
            viewButton.type = 'button';
            viewButton.className = 'saved-view-btn';
            viewButton.textContent = 'View Details';
            viewButton.addEventListener('click', function () {
                showJob(job);
                var jobsSection = byId('jobs');
                if (jobsSection) jobsSection.scrollIntoView({ behavior: 'smooth' });
            });

            var removeButton = document.createElement('button');
            removeButton.type = 'button';
            removeButton.className = 'saved-remove-btn';
            removeButton.textContent = 'Remove';
            removeButton.addEventListener('click', function () {
                removeSavedJob(saved.saved_job_id, saved.job, removeButton);
            });

            actions.appendChild(viewButton);
            actions.appendChild(removeButton);
            card.appendChild(heading);
            card.appendChild(companyText);
            card.appendChild(meta);
            card.appendChild(actions);
            grid.appendChild(card);
        });
    }

    async function removeSavedJob(savedJobId, jobId, button) {
        JobEntryUI.setLoading(button, true, 'Removing...');

        try {
            if (savedJobId) {
                await JobEntryAPI.delete('/saved-jobs/' + savedJobId + '/');
            } else {
                await JobEntryAPI.delete('/saved-jobs/by-job/' + jobId + '/');
            }

            await loadSavedJobs();
        } catch (error) {
            JobEntryUI.showMessage(byId('jobsMessage'), JobEntryAPI.getErrorMessage(error), 'error');
            JobEntryUI.setLoading(button, false);
        }
    }

    async function toggleSave(button) {
        var card = button.closest('.job-card');
        if (!card) return;

        var jobId = Number(card.dataset.jobId);
        if (!jobId) return;

        if (!JobEntryAuth.getAccessToken()) {
            JobEntryAuth.redirectToLogin();
            return;
        }

        if (!JobEntryAuth.hasRole(state.user, 'job_seeker')) {
            JobEntryUI.showMessage(byId('jobsMessage'), 'Please log in with a Job Seeker account to save jobs.', 'error');
            return;
        }

        var isSaved = state.savedIds.has(jobId);
        button.disabled = true;

        try {
            if (isSaved) {
                await JobEntryAPI.delete('/saved-jobs/by-job/' + jobId + '/');
            } else {
                await JobEntryAPI.post('/saved-jobs/', { job: jobId });
            }

            await loadSavedJobs();
        } catch (error) {
            JobEntryUI.showMessage(byId('jobsMessage'), JobEntryAPI.getErrorMessage(error), 'error');
        } finally {
            button.disabled = false;
        }
    }

    function categoryIcon(name) {
        var value = String(name || '').toLowerCase();

        if (value.indexOf('frontend') !== -1 || value.indexOf('web') !== -1) return '💻';
        if (value.indexOf('backend') !== -1 || value.indexOf('python') !== -1) return '⚙️';
        if (value.indexOf('full stack') !== -1) return '🚀';
        if (value.indexOf('ui') !== -1 || value.indexOf('design') !== -1) return '🎨';
        if (value.indexOf('data') !== -1) return '📊';
        if (value.indexOf('market') !== -1) return '📢';
        if (value.indexOf('security') !== -1) return '🔐';
        if (value.indexOf('cloud') !== -1) return '☁️';

        return '💼';
    }

    async function loadCategories() {
        var grid = byId('categoriesGrid');
        if (!grid) return;

        try {
            var categories = await JobEntryAPI.get('/categories/');

            grid.innerHTML = '';

            if (!categories.length) {
                grid.appendChild(gridMessage('No job categories are available.'));
                return;
            }

            categories.forEach(function (category) {
                var card = document.createElement('a');
                card.className = 'category-card';
                card.href = '#jobs';

                var icon = document.createElement('div');
                icon.className = 'category-icon';
                icon.textContent = categoryIcon(category.category_name);

                var heading = document.createElement('h3');
                heading.textContent = category.category_name;

                var description = document.createElement('p');
                description.textContent = category.description || 'Explore jobs in this category.';

                var link = document.createElement('span');
                link.textContent = 'Explore Jobs →';

                card.appendChild(icon);
                card.appendChild(heading);
                card.appendChild(description);
                card.appendChild(link);

                card.addEventListener('click', function () {
                    state.categoryId = category.category_id;
                    state.companyFilter = null;
                    var searchInput = byId('jobSearch');
                    if (searchInput) searchInput.value = '';
                    searchJobs();
                });

                grid.appendChild(card);
            });
        } catch (error) {
            grid.innerHTML = '';
            grid.appendChild(gridMessage(JobEntryAPI.getErrorMessage(error)));
        }
    }

    async function loadCompanies() {
        var grid = byId('companiesGrid');
        if (!grid) return;

        try {
            var data = await JobEntryAPI.get('/companies/', { params: { page_size: 6 } });
            var companies = (data && data.results ? data.results : data) || [];

            grid.innerHTML = '';

            if (!companies.length) {
                grid.appendChild(gridMessage('No companies are available yet.'));
                return;
            }

            companies.forEach(function (company, index) {
                var card = document.createElement('div');
                card.className = 'company-card';

                var logo = document.createElement('div');
                logo.className = 'featured-logo ' + FEATURED_LOGO_VARIANTS[index % FEATURED_LOGO_VARIANTS.length];
                logo.textContent = logoInitial(company.company_name);

                var heading = document.createElement('h3');
                heading.textContent = company.company_name;

                var description = document.createElement('p');
                description.textContent = company.industry || company.company_description || 'Employer';

                var link = document.createElement('span');
                link.textContent = 'Explore Jobs →';

                card.appendChild(logo);
                card.appendChild(heading);
                card.appendChild(description);
                card.appendChild(link);

                card.addEventListener('click', function () {
                    var searchInput = byId('jobSearch');
                    if (searchInput) searchInput.value = company.company_name;
                    state.categoryId = null;
                    state.companyFilter = company.company_id;
                    searchJobs();
                });

                grid.appendChild(card);
            });
        } catch (error) {
            grid.innerHTML = '';
            grid.appendChild(gridMessage(JobEntryAPI.getErrorMessage(error)));
        }
    }

    function updateNavigation(user) {
        var isAuthenticated = Boolean(user && JobEntryAuth.getAccessToken());
        var loginLink = byId('loginLink');
        var registerLink = byId('registerLink');
        var logoutLink = byId('navLogout');
        var roleLinks = document.querySelectorAll('#dashboardMenu a[data-role]');

        if (loginLink) loginLink.style.display = isAuthenticated ? 'none' : '';
        if (registerLink) registerLink.style.display = isAuthenticated ? 'none' : '';
        if (logoutLink) logoutLink.style.display = isAuthenticated ? '' : 'none';

        roleLinks.forEach(function (link) {
            var visible = !isAuthenticated ||
                link.dataset.role === JobEntryAuth.normalizeRole(user && user.role);
            link.style.display = visible ? '' : 'none';
        });
    }

    function closeReportBox() {
        var reportBox = byId('reportBox');
        if (reportBox) reportBox.style.display = 'none';
    }

    async function submitJobReport() {
        var message = byId('applyMessage');
        var reason = byId('reportReason');
        var details = byId('reportDetails');
        var submitButton = byId('submitReportBtn');

        if (!state.selectedJob) return;

        if (!JobEntryAuth.getAccessToken()) {
            JobEntryAuth.redirectToLogin();
            return;
        }

        if (!JobEntryAuth.hasRole(state.user, 'job_seeker')) {
            JobEntryUI.showMessage(
                message,
                'Please log in with a Job Seeker account to report a job.',
                'error'
            );
            return;
        }

        if (!reason || !reason.value) {
            JobEntryUI.showMessage(message, 'Please select a reason for reporting this job.', 'error');
            return;
        }

        JobEntryUI.clearMessage(message);
        JobEntryUI.setLoading(submitButton, true, 'Submitting...');

        try {
            await JobEntryAPI.post('/jobs/' + state.selectedJob.job_id + '/report/', {
                reason: reason.value,
                details: details ? details.value.trim() : ''
            });
            closeReportBox();
            if (reason) reason.value = '';
            if (details) details.value = '';
            JobEntryUI.showMessage(
                message,
                'Thank you. This job has been reported to the administrators.',
                'success'
            );
        } catch (error) {
            JobEntryUI.showMessage(message, JobEntryAPI.getErrorMessage(error), 'error');
        } finally {
            JobEntryUI.setLoading(submitButton, false);
        }
    }

    function bindEvents() {
        var notificationButton = byId('notificationBtn');
        if (notificationButton) {
            notificationButton.addEventListener('click', function () {
                var isAuthenticated = Boolean(state.user && JobEntryAuth.getAccessToken());
                window.location.href = isAuthenticated
                    ? '/notifications'
                    : (JobEntryAuth.loginUrl ? JobEntryAuth.loginUrl() : '/login');
            });
        }

        var logoutLink = byId('navLogout');
        if (logoutLink) {
            logoutLink.addEventListener('click', async function (event) {
                event.preventDefault();
                await JobEntryAuth.logout();
                window.location.href = '/';
            });
        }

        var inputs = [
            byId('jobSearch'),
            byId('heroLocation'),
            document.querySelector('.filter-sidebar input[type="text"]')
        ];

        inputs.forEach(function (input) {
            if (!input) return;
            input.addEventListener('keydown', function (event) {
                if (event.key === 'Enter') searchJobs();
            });
        });

        document.querySelectorAll('.filter-sidebar input[type="checkbox"]').forEach(function (input) {
            input.addEventListener('change', searchJobs);
        });

        document.querySelectorAll('.popular-searches a[data-search]').forEach(function (link) {
            link.addEventListener('click', function () {
                var searchInput = byId('jobSearch');
                if (searchInput) searchInput.value = link.dataset.search;
                state.categoryId = null;
                state.companyFilter = null;
                searchJobs();
            });
        });

        var applyButton = byId('applyJobBtn');
        if (applyButton) applyButton.addEventListener('click', applyToSelectedJob);

        var openReportBtn = byId('openReportBtn');
        if (openReportBtn) {
            openReportBtn.addEventListener('click', function () {
                var reportBox = byId('reportBox');
                if (!reportBox) return;
                var isOpen = reportBox.style.display !== 'none';
                reportBox.style.display = isOpen ? 'none' : 'block';
                if (!isOpen) {
                    var reason = byId('reportReason');
                    if (reason) reason.focus();
                }
            });
        }

        var cancelReportBtn = byId('cancelReportBtn');
        if (cancelReportBtn) {
            cancelReportBtn.addEventListener('click', closeReportBox);
        }

        var submitReportBtn = byId('submitReportBtn');
        if (submitReportBtn) {
            submitReportBtn.addEventListener('click', submitJobReport);
        }
    }

    async function initialise() {
        bindEvents();

        if (JobEntryAuth.getAccessToken()) {
            try {
                state.user = await JobEntryAuth.me();
            } catch (error) {
                JobEntryAuth.clearSession();
            }
        }

        updateNavigation(state.user);

        await loadSavedJobs();
        await searchJobs();
        await Promise.all([loadCategories(), loadCompanies()]);
    }

    window.getSelectedFilters = getSelectedFilters;
    window.searchJobs = searchJobs;
    window.resetFilters = resetFilters;
    window.toggleSave = toggleSave;
    window.showJob = showJob;

    document.addEventListener('DOMContentLoaded', initialise);
})();
