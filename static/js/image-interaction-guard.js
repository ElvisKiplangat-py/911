// Discourage casual saving or opening of inline images. This is a UI guard only:
// public image URLs remain accessible to browsers and cannot be made download-proof.
document.querySelectorAll("img").forEach(image => {
    image.draggable = false;
    image.style.webkitUserDrag = "none";
    image.style.userSelect = "none";
});

document.addEventListener("click", event => {
    const image = event.target instanceof Element ? event.target.closest("img") : null;
    if (!image) return;

    const imageLink = image.closest("a[href]");
    if (imageLink && /\.(?:avif|gif|jpe?g|png|svg|webp)$/i.test(new URL(imageLink.href).pathname)) {
        event.preventDefault();
        event.stopPropagation();
    }
}, true);

document.addEventListener("contextmenu", event => {
    if (event.target instanceof Element && event.target.closest("img")) {
        event.preventDefault();
    }
});

document.addEventListener("dragstart", event => {
    if (event.target instanceof Element && event.target.closest("img")) {
        event.preventDefault();
    }
});
