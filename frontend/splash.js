class SplashScene {
  constructor(onCompleteCallback) {
    this.onComplete = onCompleteCallback;
    this.animationFrameId = null;

    // Zengin Difüzyon Parçacık Havuzu
    this.diffusionChars = [
      "█", "▓", "▒", "░", "▌", "▀",
      "⠿", "⠷", "⠯", "⠽", "⠵",
      "#", "%", "&", "$", "@",
      "*", "+", "=", "-", ":"
    ];
  }

  mount() {
    const viewport = document.getElementById('app-viewport');
    if (!viewport) return;

    const splashSection = document.createElement('section');
    splashSection.id = 'splash-scene';
    splashSection.className = 'scene active';

    splashSection.innerHTML = `
      <canvas id="ascii-space-canvas" class="ascii-space-canvas"></canvas>
    `;

    viewport.appendChild(splashSection);

    this.container = splashSection;
    this.canvas = document.getElementById('ascii-space-canvas');
    this.ctx = this.canvas.getContext('2d');

    this.initCanvasSize();
    this.initStarfield();
    this.initLogoTargets();
    this.runSequence();
  }

  initCanvasSize() {
    const dpr = window.devicePixelRatio || 1;
    this.width = window.innerWidth;
    this.height = window.innerHeight;
    this.canvas.width = this.width * dpr;
    this.canvas.height = this.height * dpr;
    this.ctx.scale(dpr, dpr);
  }

  initStarfield() {
    this.stars = [];
    const count = 130;
    for (let i = 0; i < count; i++) {
      this.stars.push({
        x: (Math.random() - 0.5) * this.width * 2.5,
        y: (Math.random() - 0.5) * this.height * 2.5,
        z: Math.random() * 800 + 100,
        char: ["·", "•", "°", "⠠", "⠄"][Math.floor(Math.random() * 5)],
        twinkleSpeed: Math.random() * 1.5 + 0.8
      });
    }
  }

  initLogoTargets() {
    this.titleText = "ASCII ART Studio";
    this.subText = "HIGH PERFORMANCE TERMINAL VISION ENGINE";
    this.diffusionParticles = [];

    // Harf başına kuantum parçacığı
    const particlesPerChar = 12;

    // Ekran büyüklüğüne göre patlama alanını dengeli sınırla
    const maxNoiseX = Math.min(this.width * 0.42, 420);
    const maxNoiseY = Math.min(this.height * 0.32, 240);

    for (let i = 0; i < this.titleText.length; i++) {
      for (let p = 0; p < particlesPerChar; p++) {
        this.diffusionParticles.push({
          charIndex: i,
          noiseX: (Math.random() - 0.5) * maxNoiseX,
          noiseY: (Math.random() - 0.5) * maxNoiseY,
          currentChar: this.diffusionChars[Math.floor(Math.random() * this.diffusionChars.length)],
          hueOffset: Math.random() * 50 - 25
        });
      }
    }
  }

  async runSequence() {
    const startTime = performance.now();
    const cx = this.width / 2;
    const cy = this.height / 2;
    let isDone = false;

    // Responsive Font Ölçekleme: Büyük ekranlarda aşırı büyümesini engelleyen tavan (clamp: 24px - 42px)
    const rawFontSize = Math.min(this.width * 0.042, this.height * 0.07);
    const fontSize = Math.max(24, Math.min(42, Math.floor(rawFontSize)));

    this.ctx.font = `bold ${fontSize}px 'Fira Code', monospace`;
    const totalLogoWidth = this.ctx.measureText(this.titleText).width;
    const startX = cx - totalLogoWidth / 2;

    const letterTargets = [];
    let curX = startX;
    for (let i = 0; i < this.titleText.length; i++) {
      const char = this.titleText[i];
      const w = this.ctx.measureText(char).width;
      
      // "Studio" kelimesi index 10'da başlar ("ASCII_ART_" = 10 karakter)
      const isStudioPart = i >= 10;

      letterTargets.push({
        char: char,
        x: curX + w / 2,
        y: cy,
        isStudio: isStudioPart,
        studioIndex: isStudioPart ? i - 10 : 0
      });
      curX += w;
    }

    const renderLoop = (now) => {
      if (isDone) return;

      const elapsed = (now - startTime) / 1000;
      this.ctx.clearRect(0, 0, this.width, this.height);

      // 1. DERİN UZAY YILDIZ ALANI
      this.ctx.font = "11px 'Fira Code', monospace";
      this.ctx.textAlign = "center";
      const warpSpeed = elapsed < 2.4 ? 20 + elapsed * 14 : 45;

      for (let star of this.stars) {
        const sz = star.z - (elapsed * warpSpeed);
        const currentZ = sz <= 0 ? sz + 800 : sz;
        const k = 320 / currentZ;
        const sx = cx + star.x * k;
        const sy = cy + star.y * k;

        if (sx > 0 && sx < this.width && sy > 0 && sy < this.height) {
          const alpha = 0.22 + (Math.sin(elapsed * star.twinkleSpeed) + 1) * 0.26;
          this.ctx.fillStyle = `rgba(180, 205, 230, ${alpha})`;
          this.ctx.fillText(star.char, sx, sy);
        }
      }

      // 2. DİFÜZYON & KARAKTER YAKINSAMASI
      if (elapsed >= 0.5) {
        const diffP = Math.min(1, (elapsed - 0.5) / 1.7);
        const convergence = 1 - Math.pow(diffP, 2.2);

        // A. Dağınık Kuantum Parçacıkları
        if (convergence > 0.02) {
          for (let p of this.diffusionParticles) {
            const target = letterTargets[p.charIndex];
            const px = target.x + p.noiseX * convergence;
            const py = target.y + p.noiseY * convergence;

            if (Math.random() < 0.22) {
              p.currentChar = this.diffusionChars[Math.floor(Math.random() * this.diffusionChars.length)];
            }

            // Studio parçacıkları daha canlı ve yüksek satürasyonlu renklerle uçar
            const baseHue = target.isStudio
              ? (elapsed * 120 + target.studioIndex * 45 + p.hueOffset) % 360
              : (elapsed * 75 + p.charIndex * 18 + p.hueOffset) % 360;

            const sat = target.isStudio ? "95%" : "80%";
            const light = target.isStudio ? "68%" : "62%";
            const alpha = 0.25 + (1 - convergence) * 0.75;

            this.ctx.fillStyle = `hsla(${baseHue}, ${sat}, ${light}, ${alpha})`;
            this.ctx.font = `${Math.floor(fontSize * 0.86)}px 'Fira Code', monospace`;
            this.ctx.fillText(p.currentChar, px, py);
          }
        }

        // B. Harflerin Netleşmesi & Kristalizasyonu (1.7s sonrasında)
        if (elapsed >= 1.7) {
          const lockP = Math.min(1, (elapsed - 1.7) / 0.9);
          this.ctx.font = `bold ${fontSize}px 'Fira Code', monospace`;

          for (let i = 0; i < letterTargets.length; i++) {
            const target = letterTargets[i];
            const charLock = Math.min(1, Math.max(0, lockP * 1.35 - i * 0.035));

            if (charLock > 0.05) {
              if (target.isStudio) {
                // "Studio" harflerinin tümü (S, t, u, d, i, o) dinamik canlı kromatik spektrumda parlar
                const studioHue = (elapsed * 100 + target.studioIndex * 50) % 360;
                
                this.ctx.fillStyle = `hsla(${studioHue}, 92%, 68%, ${charLock})`;
                this.ctx.shadowColor = `hsla(${studioHue}, 95%, 62%, 0.75)`;
                this.ctx.shadowBlur = 12;
              } else {
                // "ASCII_ART_" kısmı net Google stüdyo platini
                if (charLock >= 0.95) {
                  this.ctx.fillStyle = `rgba(240, 246, 252, ${charLock})`;
                  this.ctx.shadowBlur = 0;
                } else {
                  const hue = (elapsed * 80 + i * 22) % 360;
                  this.ctx.fillStyle = `hsla(${hue}, 85%, 75%, ${charLock})`;
                  this.ctx.shadowColor = `hsla(${hue}, 90%, 60%, 0.7)`;
                  this.ctx.shadowBlur = 10;
                }
              }

              this.ctx.fillText(target.char, target.x, target.y);
            }
          }
          this.ctx.shadowBlur = 0;
        }

        // 3. ALT METİN (2.4s sonrasında dengeli aralıkla açılır)
        if (elapsed >= 2.4) {
          const subAlpha = Math.min(1, (elapsed - 2.4) * 2.2);
          const subFontSize = Math.max(9, Math.min(12, Math.floor(fontSize * 0.28)));
          
          this.ctx.font = `500 ${subFontSize}px 'Fira Code', monospace`;
          this.ctx.fillStyle = `rgba(154, 160, 166, ${subAlpha})`;
          this.ctx.letterSpacing = "0.22em";
          this.ctx.fillText(this.subText, cx, cy + Math.floor(fontSize * 1.35));
        }
      }

      this.animationFrameId = requestAnimationFrame(renderLoop);
    };

    this.animationFrameId = requestAnimationFrame(renderLoop);

    await this.delay(4200);

    isDone = true;
    cancelAnimationFrame(this.animationFrameId);
    this.teardown();
  }

  teardown() {
    if (this.animationFrameId) {
      cancelAnimationFrame(this.animationFrameId);
    }

    if (!this.container) {
      if (typeof this.onComplete === 'function') this.onComplete();
      return;
    }

    this.container.classList.add('splash-fade-out');
    this.container.addEventListener('transitionend', () => {
      if (this.container && this.container.parentNode) {
        this.container.parentNode.removeChild(this.container);
      }
      if (typeof this.onComplete === 'function') {
        this.onComplete();
      }
    }, { once: true });
  }

  delay(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }
}