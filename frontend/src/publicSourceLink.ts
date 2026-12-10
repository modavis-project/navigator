export function publicSourceLink(url: string | null | undefined) {
  if (!url) return null;
  // The archived Orgelseite query uses a row ordinal. The current provider
  // opens its catalogue for these URLs, and ordinals can change between editions.
  const catalogue = /^https?:\/\/(?:www\.)?die-orgelseite\.de\/\?id=\d+$/i.test(url);
  return catalogue ? { url: "https://die-orgelseite.de/", catalogue } : { url, catalogue };
}
