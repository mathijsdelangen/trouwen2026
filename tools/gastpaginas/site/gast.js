"use strict";

(() => {
  const tiles = [...document.querySelectorAll(".tile")];
  const viewer = document.getElementById("viewer");
  const image = document.getElementById("viewer-image");
  const count = document.getElementById("viewer-count");
  const download = document.getElementById("viewer-download");
  let current = 0;

  // ---------------------------------------------------------- fotoviewer

  function show(index) {
    current = (index + tiles.length) % tiles.length;
    const tile = tiles[current];
    image.src = tile.dataset.view || tile.href;
    download.href = tile.href;
    download.setAttribute("download", tile.dataset.download);
    count.textContent = `${current + 1} / ${tiles.length}`;
    // volgende foto alvast laden
    const next = tiles[(current + 1) % tiles.length];
    new Image().src = next.dataset.view || next.href;
  }

  tiles.forEach((tile, index) => tile.addEventListener("click", (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || !viewer.showModal) return;
    event.preventDefault();
    show(index);
    viewer.showModal();
  }));

  document.getElementById("viewer-prev").addEventListener("click", () => show(current - 1));
  document.getElementById("viewer-next").addEventListener("click", () => show(current + 1));
  document.getElementById("viewer-close").addEventListener("click", () => viewer.close());
  viewer.addEventListener("close", () => { image.removeAttribute("src"); tiles[current]?.focus(); });
  viewer.addEventListener("click", (event) => { if (event.target === viewer) viewer.close(); });

  document.addEventListener("keydown", (event) => {
    if (!viewer.open) return;
    if (event.key === "ArrowLeft") show(current - 1);
    if (event.key === "ArrowRight") show(current + 1);
  });

  let touchX = null;
  image.addEventListener("touchstart", (event) => {
    touchX = event.touches.length === 1 ? event.touches[0].clientX : null;
  }, { passive: true });
  image.addEventListener("touchend", (event) => {
    if (touchX === null) return;
    const dx = event.changedTouches[0].clientX - touchX;
    if (Math.abs(dx) > 50) show(current + (dx < 0 ? 1 : -1));
    touchX = null;
  });

  // ---------------------------------------------------------- alles downloaden

  const CRC_TABLE = new Uint32Array(256).map((_, n) => {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    return c >>> 0;
  });

  function crc32(bytes) {
    let crc = 0xffffffff;
    for (let i = 0; i < bytes.length; i += 1) crc = CRC_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
    return (crc ^ 0xffffffff) >>> 0;
  }

  // Eenvoudig zip-bestand zonder compressie (JPEG's worden toch niet kleiner).
  function makeZip(files) {
    const parts = [];
    const central = [];
    let offset = 0;
    const time = (14 << 11) | (0 << 5);                       // 14:00
    const date = ((2026 - 1980) << 9) | (9 << 5) | 18;         // 18-09-2026
    for (const file of files) {
      const name = new TextEncoder().encode(file.name);
      const crc = crc32(file.data);
      const header = new DataView(new ArrayBuffer(30));
      header.setUint32(0, 0x04034b50, true);
      header.setUint16(4, 20, true);
      header.setUint16(10, time, true);
      header.setUint16(12, date, true);
      header.setUint32(14, crc, true);
      header.setUint32(18, file.data.length, true);
      header.setUint32(22, file.data.length, true);
      header.setUint16(26, name.length, true);
      parts.push(header, name, file.data);
      const entry = new DataView(new ArrayBuffer(46));
      entry.setUint32(0, 0x02014b50, true);
      entry.setUint16(4, 20, true);
      entry.setUint16(6, 20, true);
      entry.setUint16(12, time, true);
      entry.setUint16(14, date, true);
      entry.setUint32(16, crc, true);
      entry.setUint32(20, file.data.length, true);
      entry.setUint32(24, file.data.length, true);
      entry.setUint16(28, name.length, true);
      entry.setUint32(42, offset, true);
      central.push(entry, name);
      offset += 30 + name.length + file.data.length;
    }
    const size = central.reduce((sum, part) => sum + part.byteLength, 0);
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true);
    end.setUint16(8, files.length, true);
    end.setUint16(10, files.length, true);
    end.setUint32(12, size, true);
    end.setUint32(16, offset, true);
    return new Blob([...parts, ...central, end], { type: "application/zip" });
  }

  const button = document.getElementById("download-all");
  if (button) {
    const label = button.textContent;
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const files = [];
        for (const [index, tile] of tiles.entries()) {
          button.textContent = `Foto's ophalen… ${index + 1} / ${tiles.length}`;
          const response = await fetch(tile.href);
          if (!response.ok) throw new Error(response.statusText);
          files.push({ name: tile.dataset.download, data: new Uint8Array(await response.arrayBuffer()) });
        }
        const url = URL.createObjectURL(makeZip(files));
        const link = Object.assign(document.createElement("a"), { href: url, download: "mathijs-en-chantal-fotos.zip" });
        document.body.append(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
        button.textContent = label;
      } catch {
        button.textContent = "Downloaden mislukt, probeer het opnieuw";
      } finally {
        button.disabled = false;
      }
    });
  }
})();
