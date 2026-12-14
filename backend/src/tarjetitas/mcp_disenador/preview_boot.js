/* Renderizador compartido con panel/panel.js (dibujarTarjeta). Solo vista previa MCP. */
(function () {
  "use strict";
  const mxn = (c) =>
    "$" +
    (Number(c || 0) / 100).toLocaleString("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  function luminanciaHex(color) {
    const canales = [1, 3, 5].map((i) => {
      const v = parseInt(color.slice(i, i + 2), 16) / 255;
      return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * canales[0] + 0.7152 * canales[1] + 0.0722 * canales[2];
  }
  function tintaParaBase(base) {
    return luminanciaHex(base) < 0.179 ? "#FFFFFF" : "#000000";
  }

  function dibujarTarjeta(canvas, dis, persona, opciones) {
    opciones = opciones || {};
    if (!canvas) return;
    const g = canvas.getContext("2d");
    const [base, alt, accent] = dis.paleta;
    const ink = tintaParaBase(base);
    const font = dis.tipografia === "moderna" ? "Arial, Helvetica, sans-serif" : "Georgia, 'Times New Roman', serif";
    const mini = !!opciones.mini;
    g.save();
    g.scale(canvas.width / 1200, canvas.height / 750);
    g.fillStyle = base;
    g.fillRect(0, 0, 1200, 750);
    const grad = g.createLinearGradient(570, 0, 1150, 730);
    grad.addColorStop(0, base);
    grad.addColorStop(1, alt);
    g.fillStyle = grad;
    g.fillRect(0, 0, 1200, 750);
    const fondoRaw = opciones.fondoImg || null;
    if (fondoRaw && fondoRaw.width && fondoRaw.height) {
      const esc = Math.max(1200 / fondoRaw.width, 750 / fondoRaw.height);
      const w = fondoRaw.width * esc;
      const h = fondoRaw.height * esc;
      const dx = (1200 - w) * ((dis.fondo.pos_x ?? 50) / 100);
      const dy = (750 - h) * ((dis.fondo.pos_y ?? 50) / 100);
      g.drawImage(fondoRaw, dx, dy, w, h);
      const veloFoto = g.createLinearGradient(0, 0, 1200, 0);
      veloFoto.addColorStop(0, base);
      veloFoto.addColorStop(0.55, base);
      veloFoto.addColorStop(0.85, base + "00");
      g.globalAlpha = 0.88;
      g.fillStyle = veloFoto;
      g.fillRect(0, 0, 1200, 750);
      g.globalAlpha = 1;
    }
    if (!dis.fondo.limpio) {
      g.save();
      g.strokeStyle = accent;
      g.fillStyle = accent;
      g.lineWidth = mini ? 6 : 2.5;
      const circulo = (x, y, r) => {
        g.beginPath();
        g.arc(x, y, r, 0, Math.PI * 2);
        g.fill();
      };
      if (dis.plantilla === "orbita") {
        g.translate(1010, 365);
        g.rotate(-0.58);
        for (let i = 0; i < 30; i++) {
          const z = i / 29;
          g.globalAlpha = 0.35 + 0.62 * z;
          g.beginPath();
          g.ellipse(0, 0, 200 + 240 * z, 416 - 115 * z, z * 1.9, 0, Math.PI * 2);
          g.stroke();
        }
        g.globalAlpha = 1;
        circulo(-224, -185, 13);
        circulo(96, -280, 8);
        circulo(-178, 278, 6);
      } else if (dis.plantilla === "jardin") {
        for (const [x, y, r, t] of [
          [995, 210, 237, 0.18],
          [849, 570, 195, -0.13],
          [1200, 619, 145, 0.37],
        ]) {
          g.save();
          g.translate(x, y);
          g.rotate(t);
          for (let k = 0; k < 9; k++) {
            g.rotate((2 * Math.PI) / 9);
            g.beginPath();
            g.ellipse(0, -r * 0.58, r * 0.21, r * 0.52, 0, 0, 2 * Math.PI);
            g.globalAlpha = 0.82;
            g.fill();
            g.globalAlpha = 0.8;
            g.strokeStyle = base;
            g.stroke();
          }
          g.fillStyle = base;
          circulo(0, 0, r * 0.24);
          g.fillStyle = accent;
          circulo(0, 0, r * 0.11);
          g.restore();
        }
      } else if (dis.plantilla === "fiesta") {
        for (let i = 0; i < 36; i++) {
          g.save();
          g.translate(680 + ((i * 191) % 575), (i * 283) % 780);
          g.rotate(i * 2.061);
          g.globalAlpha = 0.5 + (0.48 * (i % 4)) / 3;
          g.fillStyle = i % 3 ? accent : ink;
          if (i % 3 === 0) circulo(0, 0, 9 + (i % 20));
          else if (i % 3 === 1) {
            g.beginPath();
            for (let j = 0; j < 8; j++) {
              const a = (j * Math.PI) / 4;
              const r = j % 2 ? 16 : 49;
              g.lineTo(r * Math.cos(a), r * Math.sin(a));
            }
            g.closePath();
            g.fill();
          } else g.fillRect(-12, -32, 24, 75);
          g.restore();
        }
      } else if (dis.plantilla === "sello") {
        g.translate(960, 380);
        g.rotate(-0.18);
        for (const r of [245, 226, 207]) {
          g.beginPath();
          g.arc(0, 0, r, 0, Math.PI * 2);
          g.stroke();
        }
        for (let j = 0; j < 60; j++) {
          g.rotate(Math.PI / 30);
          g.fillRect(0, 210, 4, j % 5 ? 6 : 14);
        }
        g.font = "italic 270px Georgia, serif";
        g.textAlign = "center";
        g.fillStyle = accent;
        g.fillText(
          (Array.from(dis.nombre_visible || "T").find((ch) => /[\p{L}\p{N}]/u.test(ch)) || "T").toUpperCase(),
          0,
          87,
          310
        );
        g.textAlign = "left";
      }
      g.restore();
    }
    if (!fondoRaw) {
      const veil = g.createLinearGradient(0, 0, 1200, 0);
      veil.addColorStop(0, base);
      veil.addColorStop(0.46, base);
      veil.addColorStop(0.72, base + "00");
      g.fillStyle = veil;
      g.fillRect(0, 0, 1200, 750);
    }
    g.strokeStyle = accent;
    g.lineWidth = 2;
    g.globalAlpha = 0.65;
    g.beginPath();
    if (g.roundRect) g.roundRect(26, 26, 1148, 698, 35);
    else g.rect(26, 26, 1148, 698);
    g.stroke();
    g.globalAlpha = 1;
    if (!mini) {
      function write(txt, x, y, size, max, f, weight) {
        f = f || font;
        weight = weight || "400";
        let px = size;
        const make = () => {
          g.font = `${weight} ${px}px ${f}`;
        };
        make();
        while (px > 30 && g.measureText(txt).width > max) {
          px -= 2;
          make();
        }
        g.fillStyle = ink;
        g.fillText(txt, x, y, max);
      }
      const logoRaw = opciones.logoImg || null;
      if (logoRaw && logoRaw.width && logoRaw.height) {
        const m = Math.min(370 / logoRaw.width, 102 / logoRaw.height);
        const w = logoRaw.width * m;
        const h = logoRaw.height * m;
        g.fillStyle = dis.logo.base === "oscura" ? "#1E2430" : "#FFFFFF";
        g.beginPath();
        if (g.roundRect) g.roundRect(83, 70, w + 32, h + 28, 15);
        else g.rect(83, 70, w + 32, h + 28);
        g.fill();
        g.drawImage(logoRaw, 99, 84, w, h);
      } else {
        const label = dis.tipografia === "editorial" ? dis.nombre_visible.toUpperCase() : dis.nombre_visible;
        const partes = Array.from(label);
        if (partes.length > 17) {
          let at = -1;
          for (let i = partes.length - 1; i >= 0; i--) {
            if (partes[i] === " " && i >= partes.length * 0.33 && i <= partes.length * 0.64) {
              at = i;
              break;
            }
          }
          if (at < 1) at = Math.ceil(partes.length / 2);
          write(partes.slice(0, at).join(""), 85, 122, 56, 460);
          write(partes.slice(at).join("").trim(), 85, 182, 56, 460);
        } else {
          write(label, 85, 160, 86, 465, font, dis.tipografia === "editorial" ? "italic" : "500");
        }
      }
      g.fillStyle = accent;
      g.fillRect(86, 273, 98, 5);
      write("Tarjeta de regalo", 86, 347, 52, 465, "Arial, sans-serif", "500");
      write(mxn(persona.monto), 78, 487, 135, 470, font, dis.tipografia === "moderna" ? "600" : "400");
      write("MXN", 87, 565, 52, 200, "Arial, sans-serif");
      write(persona.nombre ? `Para ${persona.nombre}` : "Para ti", 85, 665, 60, 453, font, dis.tipografia === "moderna" ? "500" : "italic");
      canvas.setAttribute(
        "aria-label",
        `${dis.nombre_visible || "Tu tienda"}, tarjeta de regalo de ${mxn(persona.monto)} para ${persona.nombre || "ti"}`
      );
    }
    g.restore();
  }

  function cargarImg(url) {
    return new Promise((resolve) => {
      if (!url) return resolve(null);
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => resolve(null);
      img.src = url;
    });
  }

  window.renderTarjetaMcp = async function (payload) {
    const canvas = document.getElementById("diseno-canvas");
    const dis = payload.diseno || {};
    const persona = payload.persona || { nombre: "", monto: 10000 };
    const logoImg = await cargarImg(payload.logoDataUrl);
    const fondoImg = await cargarImg(payload.fondoDataUrl);
    dibujarTarjeta(canvas, dis, persona, { logoImg, fondoImg });
    const codigo = document.getElementById("codigo-ejemplo");
    if (codigo) codigo.textContent = "•••• •••• •••• EJEM";
    window.__MCP_PREVIEW_READY__ = true;
  };
})();