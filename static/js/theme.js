// Apply the saved theme before the page draws, so it never flashes.
// (Its own file rather than inline: the page's security policy only allows
// scripts that come from Folio's own files.)
const savedTheme = localStorage.getItem("folio-theme");
if (savedTheme) document.documentElement.dataset.theme = savedTheme;
