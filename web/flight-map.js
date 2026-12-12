// De tegels uit de BRT Achtergrondkaart en Leaflet gebruiken beide EPSG:3857.
// Geef de originele WGS84-positie aan Leaflet, afronden gebeurt alleen in tekst.
const flightMap = (() => {
  const view = document.getElementById("map-view");
  const status = document.getElementById("map-state");
  const coordinates = document.getElementById("map-position");
  const coverage = [[51.868, 5.755], [52.055, 6.035]];
  const towns = [[51.919, 5.842], [51.985, 5.899]];
  let map, dot, accuracy, expiry;
  let following = true;
  let point = null;
  let outside = false;
  let needsOverview = false;

  function overview() {
    map.fitBounds(towns, {padding: [20, 16], maxZoom: 12, animate: false});
  }

  function updateButton() {
    view.disabled = !map;
    view.textContent = !point || following ? "[regio]" : "[volg drone]";
  }

  function initialize() {
    map = L.map("flight-map", {
      minZoom: 10, maxZoom: 18, maxBounds: coverage, maxBoundsViscosity: 1,
      zoomControl: false, scrollWheelZoom: false, zoomAnimation: false, fadeAnimation: false
    });
    map.attributionControl.setPrefix(false);
    L.tileLayer("/map/{z}/{x}/{y}.webp", {
      bounds: coverage, maxNativeZoom: 15, maxZoom: 18, noWrap: true,
      attribution: '<a href="https://www.pdok.nl/introductie/-/article/basisregistratie-topografie-achtergrondkaarten-brt-a-">Kadaster</a> · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>'
    }).addTo(map);
    L.control.zoom({zoomInTitle: "Inzoomen", zoomOutTitle: "Uitzoomen"}).addTo(map);
    L.control.scale({imperial: false, maxWidth: 75}).addTo(map);
    accuracy = L.circle([0, 0], {
      weight: 1, fillOpacity: 0.18, interactive: false
    });
    dot = L.circleMarker([0, 0], {
      radius: 5, color: "#fff", weight: 2, fillOpacity: 1, interactive: false
    });
    map.on("dragstart", () => { following = false; updateButton(); });
    view.addEventListener("click", () => {
      if (!point) {
        overview();
        return;
      }
      following = !following;
      if (following) map.setView(point, 15, {animate: false});
      else overview();
      updateButton();
    });
    new ResizeObserver(() => {
      if (map.getContainer().clientHeight) map.invalidateSize();
    }).observe(map.getContainer());
    overview();
  }

  function clear(message) {
    clearTimeout(expiry);
    point = null;
    outside = false;
    if (map) {
      dot.remove();
      accuracy.remove();
    }
    coordinates.hidden = true;
    status.textContent = message;
    status.classList.remove("uncertain");
    updateButton();
  }

  function update(state, requested) {
    if (!state.flight_active) {
      if (map && !needsOverview) {
        clear("Wachten op GPS-fix");
        following = true;
        needsOverview = true;
      }
      return;
    }
    if (!map) initialize();
    if (needsOverview) {
      map.invalidateSize();
      overview();
      needsOverview = false;
    }

    const d = state.drone || {};
    const lat = number(d.lat), lon = number(d.lon);
    if (![3, 4].includes(number(d.fc_fix)) || !Number.isFinite(lat) || Math.abs(lat) > 90
        || !Number.isFinite(lon) || Math.abs(lon) > 180 || (lat === 0 && lon === 0)) {
      clear("Wachten op GPS-fix");
      return;
    }
    const remaining = d.position_ttl_s * 1000 - (performance.now() - requested);
    if (!(remaining > 0)) {
      clear("GPS-positie verouderd");
      return;
    }
    clearTimeout(expiry);
    expiry = setTimeout(() => clear("GPS-positie verouderd"), remaining);
    const next = L.latLng(lat, lon);
    coordinates.textContent = lat.toFixed(7) + ", " + lon.toFixed(7);
    coordinates.hidden = false;
    if (!L.latLngBounds(coverage).contains(next)) {
      if (!outside) overview();
      outside = true;
      point = null;
      dot.remove();
      accuracy.remove();
      status.textContent = "Buiten kaartgebied Arnhem–Elst";
      status.classList.add("uncertain");
      updateButton();
      return;
    }

    const meters = number(d.position_accuracy_m);
    const hasAccuracy = Number.isFinite(meters) && meters >= 0;
    const uncertain = !hasAccuracy || meters > 10;
    const color = uncertain ? "#994a00" : "#0064ba";
    if (hasAccuracy) {
      accuracy.setLatLng(next).setRadius(meters).setStyle({color}).addTo(map);
    } else {
      accuracy.remove();
    }
    dot.setLatLng(next).setStyle({fillColor: color}).addTo(map).bringToFront();
    if (following && (!point || !next.equals(point, 0))) {
      map.setView(next, point ? map.getZoom() : 15, {animate: false});
    }
    point = next;
    outside = false;
    const source = d.heading_source === "demo" ? "Demo" : "GPS";
    status.textContent = source + (hasAccuracy
      ? " · ±" + meters.toLocaleString("nl-NL", {maximumFractionDigits: 2}) + " m horizontaal"
      : " · nauwkeurigheid onbekend");
    status.classList.toggle("uncertain", uncertain);
    updateButton();
  }

  function number(value) {
    return typeof value === "number" || (typeof value === "string" && value.trim())
      ? Number(value) : NaN;
  }

  return {update, disconnected: () => clear("Geen verbinding")};
})();
