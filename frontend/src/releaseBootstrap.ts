import type { ReleaseContext } from "./api";

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function snapshot(value: unknown): boolean {
  return typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
}

function publicContext(value: unknown): value is ReleaseContext {
  return record(value)
    && value.dataProfile === "pod-1.5-public"
    && value.releaseState === "public_release_active"
    && value.publicationAuthorized === true && value.readOnly === true
    && value.fixture === undefined
    && typeof value.releaseVersion === "string" && Boolean(value.releaseVersion.trim())
    && snapshot(value.readSnapshot)
    && (value.catalogueSnapshot === undefined || snapshot(value.catalogueSnapshot))
    && Array.isArray(value.capabilities) && value.capabilities.every(item => typeof item === "string")
    && !value.capabilities.includes("authentication")
    && ["publicationLabel", "guideUrl", "documentationUrl", "documentationPolicy", "title", "summary", "changeFocus"]
      .every(key => typeof value[key] === "string")
    && Array.isArray(value.limitations) && value.limitations.every(item => typeof item === "string")
    && Array.isArray(value.countDefinitions) && value.countDefinitions.every(item =>
      record(item) && typeof item.label === "string" && typeof item.definition === "string");
}

export function readReleaseBootstrap(document: Document): ReleaseContext | null {
  const element = document.getElementById("navigator-release-bootstrap");
  if (!element?.matches('script[type="application/json"]')) return null;
  try {
    const body: unknown = JSON.parse(element.textContent ?? "");
    return record(body) && body.version === 1 && publicContext(body.context) ? body.context : null;
  } catch {
    return null;
  }
}
