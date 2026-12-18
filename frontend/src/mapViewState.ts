export type MapCamera = {
  center: [number, number];
  zoom: number;
  bearing: number;
  pitch: number;
  projection: "mercator" | "globe";
};

export const initialMapHash = (hash: string) => new URLSearchParams(hash.replace(/^#/, ""));
export function parseMapCamera(value: string | null): MapCamera | undefined {
  if (!value || value.length > 100) return undefined;
  const [zoom, latitude, longitude, bearing, pitch, projection, extra] = value.split("/");
  const fields = [zoom, latitude, longitude, bearing, pitch];
  if (extra !== undefined || fields.some(field => !/^-?\d+(?:\.\d+)?$/.test(field ?? ""))) return undefined;
  const [z, lat, lng, b, p] = fields.map(Number);
  if (z < -2 || z > 22 || Math.abs(lat) > 85.052 || Math.abs(lng) > 180
      || Math.abs(b) > 180 || p < 0 || p > 85 || (projection !== "mercator" && projection !== "globe")) return undefined;
  return { center: [lng, lat], zoom: z, bearing: b, pitch: p, projection };
}

export function formatMapCamera({ center, zoom, bearing, pitch, projection }: MapCamera): string {
  const longitude = ((center[0] + 180) % 360 + 360) % 360 - 180;
  return [zoom.toFixed(5), center[1].toFixed(6), longitude.toFixed(6),
    bearing.toFixed(3), pitch.toFixed(3), projection].join("/");
}
