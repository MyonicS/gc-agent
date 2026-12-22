// Click a Mermaid diagram to see it large; Esc or another click closes it.
// Zensical draws each diagram in a closed shadow root, so the SVG itself is out
// of reach: the element around it is moved into a dialog and back instead.
// The listener is on the document, so it outlives navigation.instant.
document.addEventListener("click", (event) => {
  const diagram = event.target.closest("div.mermaid");
  if (!diagram || diagram.closest("dialog")) return;

  const placeholder = document.createElement("div");
  placeholder.style.height = `${diagram.offsetHeight}px`; // the page does not jump
  diagram.replaceWith(placeholder);

  const dialog = document.createElement("dialog");
  dialog.className = "diagram-zoom md-typeset";
  dialog.append(diagram);
  dialog.addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    placeholder.replaceWith(diagram);
    dialog.remove();
  });
  document.body.append(dialog);
  dialog.showModal();
});
