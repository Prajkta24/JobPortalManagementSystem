
// ================= SAVE AND UNSAVE JOBS =================

// Get saved jobs from localStorage
function getSavedJobs() {
    return JSON.parse(localStorage.getItem("savedJobs")) || [];
}

// Save or remove a job
function toggleSave(button) {
    const jobCard = button.closest(".job-card");

    if (!jobCard) return;

    const title = jobCard.querySelector("h3").textContent.trim();
    const company = jobCard.querySelector(".company-name").textContent.trim();

    let savedJobs = getSavedJobs();

    const existingIndex = savedJobs.findIndex(job =>
        job.title === title && job.company === company
    );

    if (existingIndex === -1) {
        savedJobs.push({
            title: title,
            company: company
        });

        button.classList.add("saved");
        button.innerHTML = "♥";

    } else {
        savedJobs.splice(existingIndex, 1);

        button.classList.remove("saved");
        button.innerHTML = "♡";
    }

    localStorage.setItem("savedJobs", JSON.stringify(savedJobs));
}


// ================= DISPLAY SELECTED JOB DETAILS =================

function showJob(title, company, salary, location, description) {
    document.getElementById("detailTitle").textContent = title;
    document.getElementById("detailCompany").textContent = company;
    document.getElementById("detailSalary").textContent = salary;
    document.getElementById("detailLocation").textContent = location;
    document.getElementById("detailDescription").textContent = description;

    document.getElementById("detailLogo").textContent =
        company.charAt(0).toUpperCase();
}


// ================= GET SELECTED FILTERS =================

function getSelectedFilters() {
    const groups = document.querySelectorAll(".filter-group");

    const filters = {};

    groups.forEach(group => {
        const heading = group.querySelector("h4");

        if (!heading) return;

        const groupName = heading.textContent.trim().toLowerCase();

        const selected = Array.from(
            group.querySelectorAll('input[type="checkbox"]:checked')
        ).map(input => input.parentElement.textContent.trim().toLowerCase());

        filters[groupName] = selected;
    });

    return filters;
}


// ================= SEARCH AND FILTER JOBS =================

function searchJobs() {
    const searchInput = document.getElementById("jobSearch");
    const heroLocationInput = document.getElementById("heroLocation");

    const sidebarLocationInput = document.querySelector(
        '.filter-sidebar input[type="text"]'
    );

    const searchValue = searchInput
        ? searchInput.value.trim().toLowerCase()
        : "";

    const heroLocation = heroLocationInput
        ? heroLocationInput.value.trim().toLowerCase()
        : "";

    const sidebarLocation = sidebarLocationInput
        ? sidebarLocationInput.value.trim().toLowerCase()
        : "";

    const locationValue = heroLocation || sidebarLocation;

    const filters = getSelectedFilters();

    const jobCards = document.querySelectorAll(".job-card");

    jobCards.forEach(card => {
        const title = card.querySelector("h3")?.textContent.toLowerCase() || "";

        const company = card.querySelector(".company-name")?.textContent.toLowerCase() || "";

        const jobText = card.textContent.toLowerCase();

        const tags = Array.from(
            card.querySelectorAll(".job-tags span")
        ).map(tag => tag.textContent.trim().toLowerCase());

        const salaryText = card.querySelector(
            ".job-card-bottom strong"
        )?.textContent || "";

        const locationText = card.querySelector(
            ".job-card-bottom p"
        )?.textContent.toLowerCase() || "";

        const salary = Number(salaryText.replace(/[^\d]/g, ""));

        // Search by title, company or keywords
        const matchesSearch =
            searchValue === "" || jobText.includes(searchValue);

        // Search by location
        const matchesLocation =
            locationValue === "" || locationText.includes(locationValue);

        // Work Mode filter
        const selectedModes = filters["work mode"] || [];

        const matchesMode =
            selectedModes.length === 0 ||
            selectedModes.some(mode => tags.includes(mode));

        // Job Type filter
        const selectedTypes = filters["job type"] || [];

        const matchesType =
            selectedTypes.length === 0 ||
            selectedTypes.some(type => tags.includes(type));

        // Salary Range filter
        const selectedSalaries = filters["salary range"] || [];

        const matchesSalary =
            selectedSalaries.length === 0 ||
            selectedSalaries.some(range => {
                if (range.includes("10,000") && range.includes("20,000")) {
                    return salary >= 10000 && salary <= 20000;
                }

                if (range.includes("20,000") && range.includes("40,000")) {
                    return salary > 20000 && salary <= 40000;
                }

                if (range.includes("40,000") && range.includes("60,000")) {
                    return salary > 40000 && salary <= 60000;
                }

                if (range.includes("60,000+")) {
                    return salary > 60000;
                }

                return false;
            });

        // Job Function filter
        const selectedFunctions = filters["job function"] || [];

        const matchesFunction =
            selectedFunctions.length === 0 ||
            selectedFunctions.some(jobFunction => {
                if (jobFunction === "frontend developer") {
                    return title.includes("frontend");
                }

                if (jobFunction === "backend developer") {
                    return title.includes("backend");
                }

                if (jobFunction === "full stack developer") {
                    return title.includes("full stack");
                }

                if (jobFunction === "ui/ux designer") {
                    return title.includes("ui/ux");
                }

                if (jobFunction === "data analyst") {
                    return title.includes("data analyst");
                }

                return title.includes(jobFunction);
            });

        // Display only jobs matching every active filter
        const shouldShow =
            matchesSearch &&
            matchesLocation &&
            matchesMode &&
            matchesType &&
            matchesSalary &&
            matchesFunction;

        card.style.display = shouldShow ? "" : "none";
    });
}


// ================= RESET FILTERS =================

function resetFilters() {
    document.querySelectorAll(
        '.filter-sidebar input[type="checkbox"]'
    ).forEach(input => {
        input.checked = false;
    });

    const sidebarLocationInput = document.querySelector(
        '.filter-sidebar input[type="text"]'
    );

    const searchInput = document.getElementById("jobSearch");
    const heroLocationInput = document.getElementById("heroLocation");

    if (sidebarLocationInput) sidebarLocationInput.value = "";
    if (searchInput) searchInput.value = "";
    if (heroLocationInput) heroLocationInput.value = "";

    searchJobs();
}


// ================= INITIALIZE PAGE EVENTS =================

document.addEventListener("DOMContentLoaded", function () {

    const searchInput = document.getElementById("jobSearch");
    const heroLocationInput = document.getElementById("heroLocation");

    const sidebarLocationInput = document.querySelector(
        '.filter-sidebar input[type="text"]'
    );


    // Restore saved jobs after refreshing
    const savedJobs = getSavedJobs();

    document.querySelectorAll(".job-card").forEach(card => {
        const title = card.querySelector("h3").textContent.trim();
        const company = card.querySelector(".company-name").textContent.trim();

        const isSaved = savedJobs.some(job =>
            job.title === title && job.company === company
        );

        const saveButton = card.querySelector(
            'button[onclick*="toggleSave"]'
        );

        if (saveButton && isSaved) {
            saveButton.classList.add("saved");
            saveButton.innerHTML = "♥";
        }
    });


    // Search when pressing Enter
    [searchInput, heroLocationInput, sidebarLocationInput].forEach(input => {
        if (input) {
            input.addEventListener("keydown", function (event) {
                if (event.key === "Enter") {
                    searchJobs();
                }
            });
        }
    });


    // Apply filters whenever a checkbox changes
    document.querySelectorAll(
        '.filter-sidebar input[type="checkbox"]'
    ).forEach(input => {
        input.addEventListener("change", searchJobs);
    });


    // Popular search keywords
    document.querySelectorAll(
        ".popular-searches a[data-search]"
    ).forEach(link => {
        link.addEventListener("click", function () {
            if (searchInput) {
                searchInput.value = link.dataset.search;
                searchJobs();
            }
        });
    });

});
