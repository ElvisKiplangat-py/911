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
        const options = Array.from(select.options).map((option) => {
            const name = option.textContent.trim();
            const code = option.value.trim().toUpperCase();
            option.dataset.countryName = name;
            option.dataset.countryCode = code;
            const flag = flagFor(code);
            if (flag) option.textContent = `${flag}  ${name}`;
            return { option, name, code, flag };
        });

        // Keep the older above-select search on admin and country setup forms.
        const legacySearch = document.getElementById(select.dataset.searchInput);
        if (legacySearch) {
            const status = document.createElement("span");
            status.className = "country-search-status";
            status.id = `${select.id || "country-picker"}-search-status`;
            status.setAttribute("role", "status");
            status.setAttribute("aria-live", "polite");
            select.insertAdjacentElement("afterend", status);
            legacySearch.setAttribute("aria-describedby", status.id);

            const filterOptions = () => {
                const query = normalize(legacySearch.value.trim());
                let matchCount = 0;
                options.forEach(({ option, name, code }) => {
                    const isPlaceholder = !option.value;
                    const matchesQuery = !query || (!isPlaceholder && normalize(`${name} ${code}`).includes(query));
                    if (matchesQuery) matchCount += isPlaceholder ? 0 : 1;
                    option.hidden = !matchesQuery && option.value !== select.value;
                });
                status.dataset.noResults = query && matchCount === 0 ? "true" : "false";
                status.textContent = !query
                    ? ""
                    : matchCount === 0
                        ? "No matching countries. Clear the search to see all countries."
                        : `${matchCount} ${matchCount === 1 ? "country" : "countries"} found.`;
            };

            legacySearch.addEventListener("input", filterOptions);
            select.addEventListener("change", filterOptions);
            return;
        }

        // Registration uses a searchable menu that opens from the country control.
        const wrapper = document.createElement("div");
        wrapper.className = "country-picker";
        wrapper.id = `${select.id || "country-picker"}-widget`;
        select.insertAdjacentElement("beforebegin", wrapper);
        wrapper.append(select);

        const trigger = document.createElement("button");
        trigger.type = "button";
        trigger.className = "country-picker-trigger";
        trigger.id = `${select.id || "country-picker"}-trigger`;
        trigger.setAttribute("role", "combobox");
        trigger.setAttribute("aria-haspopup", "listbox");
        trigger.setAttribute("aria-expanded", "false");
        trigger.setAttribute("aria-controls", `${select.id || "country-picker"}-list`);

        const triggerLabel = document.createElement("span");
        triggerLabel.className = "country-picker-value";
        const chevron = document.createElement("span");
        chevron.className = "country-picker-chevron";
        chevron.setAttribute("aria-hidden", "true");
        chevron.textContent = "⌄";
        trigger.append(triggerLabel, chevron);

        const panel = document.createElement("div");
        panel.className = "country-picker-panel";
        panel.id = `${select.id || "country-picker"}-panel`;
        panel.hidden = true;

        const search = document.createElement("input");
        search.className = "country-picker-search";
        search.type = "search";
        search.placeholder = "Search countries";
        search.setAttribute("aria-label", "Search countries by name or code");
        search.setAttribute("autocomplete", "off");
        search.dataset.optional = "true";

        const list = document.createElement("div");
        list.className = "country-picker-list";
        list.id = `${select.id || "country-picker"}-list`;
        list.setAttribute("role", "listbox");
        list.setAttribute("aria-label", "Countries");

        const status = document.createElement("span");
        status.className = "country-picker-status";
        status.setAttribute("role", "status");
        status.setAttribute("aria-live", "polite");

        panel.append(search, list, status);
        wrapper.append(trigger, panel);

        select.classList.add("country-picker-native");
        select.tabIndex = -1;
        select.setAttribute("aria-hidden", "true");
        if (select.required) trigger.setAttribute("aria-required", "true");

        let activeIndex = -1;
        let visibleOptions = [];

        const currentEntry = () => options.find(({ option }) => option.value && option.value === select.value);
        const updateTrigger = () => {
            const selected = currentEntry();
            if (selected) {
                triggerLabel.textContent = `${selected.flag ? `${selected.flag}  ` : ""}${selected.name}`;
                trigger.classList.add("has-value");
            } else {
                triggerLabel.textContent = options.find(({ option }) => !option.value)?.name || "Select a country";
                trigger.classList.remove("has-value");
            }
            trigger.setAttribute("aria-label", selected ? `Country: ${selected.name}` : "Select a country");
        };

        const close = ({ returnFocus = false } = {}) => {
            panel.hidden = true;
            trigger.setAttribute("aria-expanded", "false");
            trigger.classList.remove("is-open");
            search.value = "";
            renderOptions();
            if (returnFocus) trigger.focus();
        };

        const choose = (entry) => {
            if (!entry || !entry.option.value) return;
            select.value = entry.option.value;
            select.dispatchEvent(new Event("change", { bubbles: true }));
            updateTrigger();
            status.textContent = "";
            trigger.removeAttribute("aria-invalid");
            close({ returnFocus: true });
        };

        const renderOptions = () => {
            const query = normalize(search.value.trim());
            visibleOptions = options.filter(({ option, name, code }) =>
                option.value && (!query || normalize(`${name} ${code}`).includes(query))
            );
            list.replaceChildren();
            visibleOptions.forEach((entry, index) => {
                const item = document.createElement("button");
                item.type = "button";
                item.className = "country-picker-option";
                item.setAttribute("role", "option");
                item.setAttribute("aria-selected", entry.option.value === select.value ? "true" : "false");
                item.dataset.index = String(index);
                if (entry.flag) {
                    const flag = document.createElement("span");
                    flag.className = "country-picker-flag";
                    flag.setAttribute("aria-hidden", "true");
                    flag.textContent = entry.flag;
                    item.append(flag);
                }
                const nameNode = document.createElement("span");
                nameNode.className = "country-picker-option-name";
                nameNode.textContent = entry.name;
                const codeNode = document.createElement("span");
                codeNode.className = "country-picker-option-code";
                codeNode.textContent = entry.code;
                item.append(nameNode, codeNode);
                item.addEventListener("mousedown", (event) => event.preventDefault());
                item.addEventListener("click", () => choose(entry));
                list.append(item);
            });

            if (activeIndex >= visibleOptions.length) activeIndex = visibleOptions.length - 1;
            status.textContent = query && visibleOptions.length === 0
                ? "No countries match that search."
                : "";
        };

        const open = (initialQuery = "") => {
            panel.hidden = false;
            trigger.setAttribute("aria-expanded", "true");
            trigger.classList.add("is-open");
            search.value = initialQuery;
            activeIndex = -1;
            renderOptions();
            search.focus();
            if (initialQuery) search.setSelectionRange(initialQuery.length, initialQuery.length);
        };

        trigger.addEventListener("click", () => {
            if (panel.hidden) open();
            else close();
        });

        trigger.addEventListener("keydown", (event) => {
            if (event.key === "ArrowDown" || event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                open();
            } else if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
                event.preventDefault();
                open(event.key);
            }
        });

        search.addEventListener("input", () => {
            activeIndex = -1;
            renderOptions();
        });

        search.addEventListener("keydown", (event) => {
            if (event.key === "Escape") {
                event.preventDefault();
                close({ returnFocus: true });
            } else if (event.key === "ArrowDown" && visibleOptions.length) {
                event.preventDefault();
                activeIndex = Math.min(activeIndex + 1, visibleOptions.length - 1);
                list.querySelector(`[data-index="${activeIndex}"]`)?.focus();
            } else if (event.key === "Enter" && visibleOptions.length) {
                event.preventDefault();
                choose(visibleOptions[activeIndex >= 0 ? activeIndex : 0]);
            }
        });

        list.addEventListener("keydown", (event) => {
            if (event.key === "Escape") {
                event.preventDefault();
                close({ returnFocus: true });
            } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                event.preventDefault();
                const direction = event.key === "ArrowDown" ? 1 : -1;
                activeIndex = Math.max(0, Math.min(activeIndex + direction, visibleOptions.length - 1));
                list.querySelector(`[data-index="${activeIndex}"]`)?.focus();
            } else if (event.key === "Enter" && activeIndex >= 0) {
                event.preventDefault();
                choose(visibleOptions[activeIndex]);
            } else if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
                search.focus();
                search.value += event.key;
                search.dispatchEvent(new Event("input", { bubbles: true }));
            }
        });

        document.addEventListener("click", (event) => {
            if (!wrapper.contains(event.target) && !panel.hidden) close();
        });

        select.addEventListener("change", updateTrigger);
        select.addEventListener("invalid", (event) => {
            event.preventDefault();
            trigger.setAttribute("aria-invalid", "true");
            open();
            status.textContent = "Please choose your country.";
        });

        updateTrigger();
        renderOptions();
    });
})();
