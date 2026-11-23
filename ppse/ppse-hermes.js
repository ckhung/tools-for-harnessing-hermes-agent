// Interaction model:
//  - mouseover: temporarily expand (pure CSS :hover, non-expanded turns only)
//  - click:     toggle .expanded (persists after mouse leaves)
document.querySelectorAll(".turn").forEach((turn) => {
  turn.addEventListener("click", () => turn.classList.toggle("expanded"));
});

// Optional: Escape collapses all expanded turns.
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    document.querySelectorAll(".turn.expanded").forEach((t) => t.classList.remove("expanded"));
  }
});
