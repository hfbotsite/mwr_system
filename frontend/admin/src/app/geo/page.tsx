"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { Map as MlMap, MapLayerMouseEvent } from "maplibre-gl";

import { apiFetch, usePermission } from "@/lib/api";

interface GeoCounts {
  country_code: string;
  users: number;
}
interface EurasiaFeature {
  type: "Feature";
  properties: { iso: string; name: string; centroid: [number, number] };
  geometry: unknown;
}
interface EurasiaCollection {
  type: "FeatureCollection";
  features: EurasiaFeature[];
}
interface GeoUser {
  id: number;
  email: string;
  display_name: string | null;
  status: string;
  locale: string | null;
}

interface Selection {
  iso: string;
  name: string;
  count: number;
}

const DATA_URL = "/geo/world.json";

function buildSources(geo: EurasiaCollection, counts: Record<string, number>) {
  const features = geo.features.map(
    (f): EurasiaFeature & { properties: { users: number } } => ({
      type: "Feature",
      properties: {
        ...f.properties,
        users: counts[f.properties.iso] ?? 0,
      },
      geometry: f.geometry,
    }),
  );
  const countries = {
    type: "FeatureCollection" as const,
    features,
  };
  const badges = {
    type: "FeatureCollection" as const,
    features: features
      .filter((f) => f.properties.users > 0)
      .map((f) => ({
        type: "Feature" as const,
        properties: { iso: f.properties.iso, users: f.properties.users },
        geometry: {
          type: "Point" as const,
          coordinates: f.properties.centroid,
        },
      })),
  };
  return { countries, badges };
}

export default function GeoPage() {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MlMap | null>(null);
  const hoverRef = useRef<string | null>(null);
  const selectedRef = useRef<string | null>(null);
  const usersRequestIdRef = useRef(0);

  const [selection, setSelection] = useState<Selection | null>(null);
  const [users, setUsers] = useState<GeoUser[] | null>(null);
  const [usersLoading, setUsersLoading] = useState(false);
  const [hover, setHover] = useState<{
    x: number;
    y: number;
    name: string;
    count: number;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const canUsersRead = usePermission("users:read");

  const openCountry = useCallback(
    async (iso: string, name: string, count: number) => {
      // Guard against stale responses: a slow answer for country A must not
      // overwrite the popup of a later click on country B (review P2).
      const requestId = ++usersRequestIdRef.current;
      setSelection({ iso, name, count });
      setUsers(null);
      if (!canUsersRead) return;
      setUsersLoading(true);
      try {
        const data = await apiFetch<{ total: number; items: GeoUser[] }>(
          `/api/v1/analytics/geo/${iso}/users`,
        );
        if (usersRequestIdRef.current !== requestId) return;
        setUsers(data.items);
      } catch (e) {
        if (usersRequestIdRef.current !== requestId) return;
        setError(e instanceof Error ? e.message : "error");
      } finally {
        if (usersRequestIdRef.current === requestId) {
          setUsersLoading(false);
        }
      }
    },
    [canUsersRead],
  );

  useEffect(() => {
    let cancelled = false;

    async function init() {
      try {
        const [geo, countsResp, maplibregl] = await Promise.all([
          fetch(DATA_URL).then((r) => {
            if (!r.ok) throw new Error(`geo data HTTP ${r.status}`);
            return r.json() as Promise<EurasiaCollection>;
          }),
          apiFetch<{ countries: GeoCounts[] }>("/api/v1/analytics/geo"),
          import("maplibre-gl"),
        ]);
        if (cancelled) return;
        // Turbopack cannot serve maplibre's bundled worker chunk — point
        // the library at the self-hosted copy in public/geo/.
        maplibregl.setWorkerUrl("/geo/maplibre-gl-worker.mjs");
        const countMap: Record<string, number> = {};
        for (const c of countsResp.countries) {
          countMap[c.country_code] = c.users;
        }
        const { countries, badges } = buildSources(geo, countMap);

        const map = new maplibregl.Map({
          container: containerRef.current!,
          style: {
            version: 8,
            sources: {},
            layers: [{ id: "bg", type: "background", paint: { "background-color": "#0b1220" } }],
          },
          center: [20, 25],
          zoom: 1.1,
          attributionControl: false,
        });
        mapRef.current = map;
        map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");

        map.on("load", () => {
          // World view: all continents fit the viewport.
          map.fitBounds(
            [
              [-170, -58],
              [185, 84],
            ],
            { padding: 16, duration: 0 },
          );
          if (cancelled) return;
          map.addSource("eurasia", {
            type: "geojson",
            data: countries as unknown as GeoJSON.FeatureCollection,
            promoteId: "iso",
          });
          map.addSource("badges", { type: "geojson", data: badges as unknown as GeoJSON.FeatureCollection });

          // Choropleth: fill intensity follows the user count.
          map.addLayer({
            id: "countries-fill",
            type: "fill",
            source: "eurasia",
            paint: {
              "fill-color": [
                "interpolate",
                ["linear"],
                ["get", "users"],
                0,
                "#22304d",
                1,
                "#1d5a52",
                10,
                "#14855c",
                50,
                "#22b573",
                200,
                "#4ade80",
              ],
              "fill-opacity": [
                "case",
                ["boolean", ["feature-state", "hover"], false],
                0.95,
                ["boolean", ["feature-state", "selected"], false],
                0.95,
                0.75,
              ],
            },
          });
          map.addLayer({
            id: "countries-outline",
            type: "line",
            source: "eurasia",
            paint: {
              // Visible country borders: mid-slate reads on both the dark
              // zero-fill and the green count fills (owner review note).
              "line-color": "#8fa3c4",
              "line-width": 1.2,
            },
          });
          map.addLayer({
            id: "countries-hoverline",
            type: "line",
            source: "eurasia",
            paint: {
              "line-color": "#38bdf8",
              "line-width": [
                "case",
                ["boolean", ["feature-state", "hover"], false],
                2.2,
                ["boolean", ["feature-state", "selected"], false],
                2.2,
                0,
              ],
            },
          });
          // Count badges: circle size follows the user count (no text
          // glyphs needed — fully offline rendering).
          map.addLayer({
            id: "count-badges",
            type: "circle",
            source: "badges",
            paint: {
              "circle-radius": [
                "interpolate",
                ["linear"],
                ["get", "users"],
                1,
                6,
                10,
                11,
                50,
                17,
                200,
                24,
              ],
              "circle-color": "#34d399",
              "circle-stroke-color": "#0b1220",
              "circle-stroke-width": 2,
              "circle-opacity": 0.9,
            },
          });

          const setHoverIso = (iso: string | null) => {
            if (hoverRef.current && hoverRef.current !== iso) {
              map.setFeatureState(
                { source: "eurasia", id: hoverRef.current },
                { hover: false },
              );
            }
            hoverRef.current = iso;
            if (iso) {
              map.setFeatureState({ source: "eurasia", id: iso }, { hover: true });
            }
          };
          const setSelectedIso = (iso: string | null) => {
            if (selectedRef.current && selectedRef.current !== iso) {
              map.setFeatureState(
                { source: "eurasia", id: selectedRef.current },
                { selected: false },
              );
            }
            selectedRef.current = iso;
            if (iso) {
              map.setFeatureState({ source: "eurasia", id: iso }, { selected: true });
            }
          };

          map.on("mousemove", "countries-fill", (e: MapLayerMouseEvent) => {
            const f = e.features?.[0];
            if (!f) return;
            const p = f.properties as { iso: string; name: string; users: number };
            setHover({ x: e.point.x, y: e.point.y, name: p.name, count: p.users });
            if (f.id !== hoverRef.current) setHoverIso(f.id as string);
          });
          map.on("mouseleave", "countries-fill", () => {
            setHoverIso(null);
            setHover(null);
          });
          map.on("click", ["countries-fill", "count-badges"], (e: MapLayerMouseEvent) => {
            const f = e.features?.[0];
            if (!f) return;
            const props = f.properties as {
              iso: string;
              name?: string;
              users: number;
            };
            setSelectedIso(props.iso);
            const country = countries.features.find(
              (c) => c.properties.iso === props.iso,
            );
            void openCountry(
              props.iso,
              props.name ?? country?.properties.name ?? props.iso,
              props.users,
            );
          });
        });
        setError(null);
        setLoading(false);
      } catch (e) {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : "error");
          setLoading(false);
        }
      }
    }

    void init();
    return () => {
      cancelled = true;
      mapRef.current?.remove();
      mapRef.current = null;
    };
  }, [openCountry]);

  const closePanel = () => {
    setSelection(null);
    setUsers(null);
    if (selectedRef.current && mapRef.current) {
      mapRef.current.setFeatureState(
        { source: "eurasia", id: selectedRef.current },
        { selected: false },
      );
    }
    selectedRef.current = null;
  };

  return (
    <div className="space-y-3">
      <h1 className="text-xl font-semibold">Geo Analytics — пользователи по странам</h1>
      {error && <div className="text-destructive">{error}</div>}
      <div className="relative">
        <div
          ref={containerRef}
          className="h-[70vh] min-h-[420px] w-full overflow-hidden rounded-lg border"
          data-testid="geo-map"
        />
        {hover && (
          <div
            className="pointer-events-none absolute z-20 rounded border border-slate-600 bg-slate-900/95 px-2 py-1 text-xs text-slate-100 shadow"
            style={{ left: hover.x + 14, top: hover.y + 14 }}
          >
            <span className="font-medium">{hover.name}</span>
            <span className="ml-2 text-emerald-400">
              пользователей: {hover.count}
            </span>
          </div>
        )}
        {loading && (
          <div className="absolute inset-0 z-10 flex items-center justify-center text-sm text-muted-foreground">
            Загрузка карты…
          </div>
        )}
        {selection && (
          <div
            className="absolute right-4 top-4 z-30 max-h-[80%] w-80 overflow-auto rounded-lg border bg-card p-3 shadow-lg"
            data-testid="geo-popup"
          >
            <div className="mb-2 flex items-start justify-between gap-2">
              <div>
                <div className="font-medium">{selection.name}</div>
                <div className="text-xs text-muted-foreground">
                  {selection.iso} · пользователей: {selection.count}
                </div>
              </div>
              <button
                className="rounded-full bg-primary px-2 py-0.5 text-xs text-primary-foreground hover:bg-primary/90"
                onClick={closePanel}
              >
                ✕
              </button>
            </div>
            {canUsersRead ? (
              usersLoading ? (
                <div className="text-sm text-muted-foreground">Загрузка…</div>
              ) : users && users.length > 0 ? (
                <ul className="space-y-1.5">
                  {users.map((u) => (
                    <li key={u.id} className="rounded border px-2 py-1.5 text-sm">
                      <div className="font-medium">{u.display_name ?? u.email}</div>
                      <div className="text-xs text-muted-foreground">{u.email}</div>
                      <div className="text-xs">
                        статус: <span className="uppercase">{u.status}</span>
                        {u.locale ? ` · ${u.locale}` : ""}
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="text-sm text-muted-foreground">
                  Пользователей из этой страны нет.
                </div>
              )
            ) : (
              <div className="text-sm text-muted-foreground">
                Список пользователей недоступен: нет права users:read
                (доступны только агрегаты).
              </div>
            )}
          </div>
        )}
        <div className="absolute bottom-4 left-4 z-10 rounded border bg-card/95 px-3 py-2 text-xs">
          <div className="mb-1 font-medium">Пользователей в стране</div>
          <div className="flex items-center gap-2">
            <span className="inline-block h-2.5 w-6 rounded-sm" style={{ background: "#22304d" }} />
            <span>0</span>
            <span className="inline-block h-2.5 w-6 rounded-sm" style={{ background: "#1d5a52" }} />
            <span>1+</span>
            <span className="inline-block h-2.5 w-6 rounded-sm" style={{ background: "#14855c" }} />
            <span>10+</span>
            <span className="inline-block h-2.5 w-6 rounded-sm" style={{ background: "#22b573" }} />
            <span>50+</span>
            <span className="inline-block h-2.5 w-6 rounded-sm" style={{ background: "#4ade80" }} />
            <span>200+</span>
          </div>
          <div className="mt-1 text-muted-foreground">
            Круг — количество (размер = число). Данные: Natural Earth (public domain).
          </div>
        </div>
      </div>
    </div>
  );
}
