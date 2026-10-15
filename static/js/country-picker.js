(() => {
    const normalize = (value) => value
        .toLowerCase()
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "");

    const flagFor = (code) => {
        if (code === "ALL") return "🌐";
        if (!/^[A-Z]{2}$/.test(code)) return "";
        return Array.from(code, (letter) =>
            String.fromCodePoint(letter.codePointAt(0) + 127397)
        ).join("");
    };

    document.querySelectorAll("select[data-country-picker]").forEach((select) => {
        const search = document.getElementById(select.dataset.searchInput);
        if (!search) return;

        const options = Array.from(select.options);
        options.forEach((option) => {
            const name = option.textContent.trim();
            const code = option.value.trim().toUpperCase();
            option.dataset.countryName = name;
            option.dataset.countryCode = code;
            const flag = flagFor(code);
            if (flag) {
                option.textContent = `${flag}  ${name}`;
            }
        });

        const status = document.createElement("span");
        status.className = "country-search-status";
        status.id = `${select.id || "country-picker"}-search-status`;
        status.setAttribute("role", "status");
        status.setAttribute("aria-live", "polite");
        select.insertAdjacentElement("afterend", status);
        search.setAttribute("aria-describedby", status.id);

        const filterOptions = () => {
            const query = normalize(search.value.trim());
            let matchCount = 0;

            options.forEach((option) => {
                const isPlaceholder = !option.value;
                const searchText = normalize(`${option.dataset.countryName} ${option.dataset.countryCode}`);
                const matchesQuery = !query || (!isPlaceholder && searchText.includes(query));
                if (matchesQuery) matchCount += isPlaceholder ? 0 : 1;

                // Keep the current value visible while filtering so typing cannot
                // accidentally clear a selection or change what the form submits.
                option.hidden = !matchesQuery && option.value !== select.value;
            });

            status.dataset.noResults = query && matchCount === 0 ? "true" : "false";
            status.textContent = !query
                ? ""
                : matchCount === 0
                    ? "No matching countries. Clear the search to see all countries."
                    : `${matchCount} ${matchCount === 1 ? "country" : "countries"} found.`;
        };

        search.addEventListener("input", filterOptions);
        select.addEventListener("change", filterOptions);
    });
})();
