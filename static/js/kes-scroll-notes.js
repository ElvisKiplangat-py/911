(() => {
    const layer = document.getElementById("kes-scroll-layer");
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (!layer || reducedMotion.matches) return;

    const noteImages = [
        "/static/img/kes-note-50.jpg",
        "/static/img/kes-note-100.jpg",
        "/static/img/kes-note-200.jpg",
        "/static/img/kes-note-500.jpg",
        "/static/img/kes-note-1000.jpg",
    ];
    const noteCount = window.innerWidth < 700 ? 6 : 10;
    const notes = [];
    const random = (min, max) => min + Math.random() * (max - min);

    for (let index = 0; index < noteCount; index += 1) {
        const element = document.createElement("span");
        const width = random(92, 136);
        const height = width * random(0.42, 0.53);
        element.className = "kes-scroll-note";
        const image = document.createElement("img");
        image.src = noteImages[index % noteImages.length];
        image.alt = "";
        image.draggable = false;
        element.appendChild(image);
        element.style.setProperty("--note-width", `${width.toFixed(1)}px`);
        element.style.setProperty("--note-height", `${height.toFixed(1)}px`);
        layer.appendChild(element);
        notes.push({
            element,
            x: random(0, Math.max(0, window.innerWidth - width)),
            y: random(-window.innerHeight, window.innerHeight),
            width,
            height,
            phase: random(0, Math.PI * 2),
            drift: random(0.04, 0.12),
            sway: random(3, 10),
            rotation: random(-8, 8),
            rotationDirection: Math.random() < 0.5 ? -1 : 1,
        });
    }

    let lastScrollY = window.scrollY;
    let lastScrollTime = performance.now();
    let targetVelocity = 0;
    let smoothedVelocity = 0;
    let lastFrameTime = performance.now();
    let frameId = 0;
    let pageVisible = !document.hidden;

    function handleScroll() {
        const now = performance.now();
        const currentScrollY = window.scrollY;
        const delta = currentScrollY - lastScrollY;
        const elapsed = Math.max(8, now - lastScrollTime);

        // Only downward scrolling adds fall speed. Upward scrolling lets the
        // existing momentum decay instead of moving notes back up the page.
        targetVelocity = delta > 0 ? Math.min(1.4, delta / elapsed) : 0;
        lastScrollY = currentScrollY;
        lastScrollTime = now;
    }

    function animate(now) {
        frameId = 0;
        const deltaTime = Math.min(32, Math.max(0, now - lastFrameTime));
        lastFrameTime = now;
        smoothedVelocity += (targetVelocity - smoothedVelocity) * 0.09;
        targetVelocity *= 0.92;
        const frameScale = deltaTime / 16.67;
        const width = window.innerWidth;
        const height = window.innerHeight;

        notes.forEach((note) => {
            note.phase += 0.012 * frameScale;
            note.y += (note.drift + smoothedVelocity * 1.15) * frameScale;
            note.rotation += note.rotationDirection * smoothedVelocity * 0.7 * frameScale;

            if (note.y > height + note.height) {
                note.y = -note.height - random(0, height * 0.18);
                note.x = random(0, Math.max(0, width - note.width));
                note.rotation = random(-8, 8);
            }

            const sway = Math.sin(note.phase) * note.sway + smoothedVelocity * Math.sin(note.phase * 0.7) * 4;
            note.element.style.transform = `translate3d(${(note.x + sway).toFixed(1)}px, ${note.y.toFixed(1)}px, 0) rotate(${note.rotation.toFixed(2)}deg)`;
        });

        if (pageVisible && !reducedMotion.matches) frameId = window.requestAnimationFrame(animate);
    }

    function startAnimation() {
        if (!pageVisible || reducedMotion.matches || frameId) return;
        lastFrameTime = performance.now();
        frameId = window.requestAnimationFrame(animate);
    }

    function stopAnimation() {
        if (!frameId) return;
        window.cancelAnimationFrame(frameId);
        frameId = 0;
    }

    window.addEventListener("scroll", handleScroll, { passive: true });
    window.addEventListener("resize", () => {
        notes.forEach((note) => {
            note.x = Math.min(note.x, Math.max(0, window.innerWidth - note.width));
        });
    }, { passive: true });
    document.addEventListener("visibilitychange", () => {
        pageVisible = !document.hidden;
        if (pageVisible) startAnimation();
        else stopAnimation();
    });
    reducedMotion.addEventListener?.("change", () => {
        if (reducedMotion.matches) stopAnimation();
        else startAnimation();
    });
    startAnimation();
})();
