// Mermaid setup for the calpdf docs.
// Diagrams are written as ```mermaid fences. The theme colors match the
// benchmark chart variables in calpdf.css, and Geist is the diagram font.

document.addEventListener("DOMContentLoaded", () => {
  const dark =
    document.body.getAttribute("data-md-color-scheme") === "slate"
  const palette = dark
    ? {
        background: "#202020",
        text: "#d4d4d4",
        line: "#8a8a8a",
        accent: "#48afff",
        node: "#2a2a2a",
      }
    : {
        background: "#ffffff",
        text: "#303030",
        line: "#676767",
        accent: "#005b92",
        node: "#f2f2f2",
      }
  window.mermaid.initialize({
    startOnLoad: false,
    theme: "base",
    fontFamily: "Geist, Merriweather, sans-serif",
    themeVariables: {
      background: palette.background,
      primaryColor: palette.node,
      primaryTextColor: palette.text,
      primaryBorderColor: palette.accent,
      lineColor: palette.line,
      secondaryColor: palette.node,
      tertiaryColor: palette.background,
      mainBkg: palette.node,
      nodeBorder: palette.accent,
      clusterBkg: palette.background,
      clusterBorder: palette.line,
      edgeLabelBackground: palette.background,
    },
  })
})

// Mermaid has a startup race: a run issued too early can fail with a syntax
// error even though the same source renders fine later. Render on load, then
// retry once, into fresh nodes, for any diagram that ended in an error state.
window.addEventListener("load", async () => {
  // Mermaid measures label text, so wait for the Geist webfont first.
  if (document.fonts && document.fonts.ready) await document.fonts.ready
  const nodes = [...document.querySelectorAll(".mermaid")]
  if (nodes.length === 0 || !window.mermaid) return
  const sources = nodes.map((node) => node.textContent)
  await window.mermaid.run({ nodes })

  const failed = nodes.filter((node) =>
    node.querySelector('svg[aria-roledescription="error"]'),
  )
  if (failed.length === 0) return
  const retry = failed.map((node) => {
    const fresh = node.cloneNode(false)
    fresh.removeAttribute("data-processed")
    fresh.textContent = sources[nodes.indexOf(node)]
    node.replaceWith(fresh)
    return fresh
  })
  await window.mermaid.run({ nodes: retry })
})
