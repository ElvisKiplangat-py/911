(() => {
    const page = document.getElementById("active-members-page");
    const body = document.getElementById("active-members-rows");
    const count = document.getElementById("active-member-count");
    const updated = document.getElementById("active-members-updated");
    if (!page || !body || !count || !updated) return;

    const makeCell = (text) => {
        const cell = document.createElement("td");
        cell.textContent = text;
        return cell;
    };

    const makeEmptyRow = () => {
        const row = document.createElement("tr");
        row.className = "active-members-empty";
        const cell = document.createElement("td");
        cell.colSpan = 4;
        cell.textContent = "No members have an active page open right now.";
        row.append(cell);
        return row;
    };

    const render = (snapshot) => {
        count.textContent = String(snapshot.count ?? 0);
        updated.textContent = snapshot.updated_at || "Just now";
        body.replaceChildren();

        if (!snapshot.members?.length) {
            body.append(makeEmptyRow());
            return;
        }

        for (const member of snapshot.members) {
            const row = document.createElement("tr");
            const memberCell = document.createElement("td");
            const name = document.createElement("strong");
            name.textContent = member.name || "Member";
            const email = document.createElement("span");
            email.className = "active-member-email";
            email.textContent = member.email || "";
            memberCell.append(name, email);

            const role = document.createElement("span");
            role.className = "active-member-role";
            role.textContent = member.role || "Member";
            const roleCell = document.createElement("td");
            roleCell.append(role);

            const status = document.createElement("span");
            status.className = "active-member-status";
            const statusDot = document.createElement("span");
            statusDot.setAttribute("aria-hidden", "true");
            status.append(statusDot, document.createTextNode(" Active"));
            const statusCell = document.createElement("td");
            statusCell.append(status);

            row.append(memberCell, roleCell, makeCell(member.last_seen || "Recently"), statusCell);
            body.append(row);
        }
    };

    let refreshing = false;
    const refresh = async () => {
        if (refreshing || document.visibilityState === "hidden") return;
        refreshing = true;
        try {
            const response = await fetch(page.dataset.refreshUrl, {
                credentials: "same-origin",
                headers: { Accept: "application/json" },
                cache: "no-store",
            });
            if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) return;
            render(await response.json());
        } catch (_) {
            // Keep the last successful snapshot visible if the network is unavailable.
        } finally {
            refreshing = false;
        }
    };

    window.setTimeout(refresh, 1_500);
    window.setInterval(refresh, 30_000);
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible") refresh();
    });
})();
