import { Component } from '@angular/core';
import { Router, NavigationEnd } from '@angular/router';
import { filter } from 'rxjs/operators';

@Component({
  selector: 'app-root',
  template: `
    <div class="app-container">
      <!-- 顶部标题栏 -->
      <header class="header">
        <div class="header-left">
          <div class="logo-icon">
            <svg width="40" height="40" viewBox="0 0 40 40">
              <polygon points="20,3 37,12 37,28 20,37 3,28 3,12"
                       fill="none" stroke="#00ccff" stroke-width="2"/>
              <polygon points="20,8 32,14 32,26 20,32 8,26 8,14"
                       fill="none" stroke="#0088ff" stroke-width="1.5"/>
              <circle cx="20" cy="20" r="4" fill="#00ccff" opacity="0.8"/>
            </svg>
          </div>
          <div class="header-text">
            <h1>海康威视门禁控制</h1>
            <span class="subtitle">HIKVISION ACCESS CONTROL SYSTEM</span>
          </div>
        </div>
        <!-- 导航 -->
        <nav class="header-nav">
          <a class="nav-link" routerLink="/" routerLinkActive="active" [routerLinkActiveOptions]="{exact: true}">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <rect x="3" y="3" width="18" height="18" rx="2"/>
              <circle cx="8.5" cy="8.5" r="1.5"/>
              <polyline points="21 15 16 10 5 21"/>
            </svg>
            监控面板
          </a>
          <a class="nav-link" routerLink="/door-stream" routerLinkActive="active">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <polygon points="23,7 16,12 23,17"/>
              <rect x="1" y="5" width="15" height="14" rx="2"/>
            </svg>
            门禁取流
          </a>
          <a class="nav-link" routerLink="/faces" routerLinkActive="active">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <circle cx="12" cy="8" r="5"/>
              <path d="M20 21a8 8 0 0 0-16 0"/>
            </svg>
            人脸管理
          </a>
          <a class="nav-link" routerLink="/reid-link" routerLinkActive="active">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/>
              <circle cx="9" cy="7" r="4"/>
              <line x1="19" y1="8" x2="19" y2="14"/>
              <line x1="22" y1="11" x2="16" y2="11"/>
            </svg>
            ReID 关联
          </a>
          <a class="nav-link" routerLink="/gait-link" routerLinkActive="active">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>
            </svg>
            步态关联
          </a>
          <a class="nav-link" routerLink="/supervised" routerLinkActive="active">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <polygon points="23,7 16,12 23,17"/>
              <rect x="1" y="5" width="15" height="14" rx="2"/>
            </svg>
            监督训练
          </a>
          <a class="nav-link" routerLink="/logs" routerLinkActive="active">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <rect x="4" y="3" width="16" height="18" rx="2"/>
              <path d="M8 8h8M8 12h8M8 16h5"/>
            </svg>
            运行日志
          </a>
        </nav>
        <div class="header-right">
          <div class="system-status">
            <span class="status-indicator online"></span>
            <span>系统运行中</span>
          </div>
          <div class="time-display">{{ currentTime }}</div>
        </div>
      </header>

      <!-- 主体内容 -->
      <main class="main-content">
        <router-outlet></router-outlet>
      </main>

      <!-- 底部状态栏 -->
      <footer class="footer">
        <div class="footer-left">
          <span>© 2024 HIKVISION</span>
          <span class="sep">|</span>
          <span>DS-2CD1345V2-LA</span>
        </div>
        <div class="footer-right">
          <span>NETWORK: <span class="online-text">CONNECTED</span></span>
        </div>
      </footer>
    </div>
  `,
  styles: [`
    .app-container {
      position: relative;
      z-index: 1;
      height: 100vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }

    /* ---- 顶部栏 ---- */
    .header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 14px 30px;
      background: linear-gradient(180deg, rgba(17,24,51,0.95) 0%, rgba(13,19,40,0.85) 100%);
      border-bottom: 1px solid var(--border-color);
      backdrop-filter: blur(10px);
      z-index: 10;
    }

    .header-left {
      display: flex;
      align-items: center;
      gap: 16px;
    }

    .logo-icon {
      animation: logo-glow 3s ease-in-out infinite;
    }

    @keyframes logo-glow {
      0%, 100% { filter: drop-shadow(0 0 6px rgba(0,200,255,0.4)); }
      50% { filter: drop-shadow(0 0 14px rgba(0,200,255,0.8)); }
    }

    .header-text h1 {
      font-family: 'Orbitron', 'Microsoft YaHei', sans-serif;
      font-size: 22px;
      font-weight: 900;
      letter-spacing: 3px;
      color: var(--text-accent);
      text-shadow: 0 0 20px rgba(0, 200, 255, 0.5);
    }

    /* ---- 导航 ---- */
    .header-nav {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-left: 30px;
    }
    .nav-link {
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 8px 16px;
      border-radius: 6px;
      color: #667788;
      text-decoration: none;
      font-size: 13px;
      transition: all 0.3s;
      border: 1px solid transparent;
    }
    .nav-link:hover {
      color: #99aabb;
      background: rgba(0, 200, 255, 0.05);
    }
    .nav-link.active {
      color: #00ccff;
      background: rgba(0, 200, 255, 0.1);
      border-color: rgba(0, 200, 255, 0.3);
    }

    .subtitle {
      font-size: 10px;
      letter-spacing: 4px;
      color: var(--text-secondary);
    }

    .header-right {
      display: flex;
      align-items: center;
      gap: 30px;
    }

    .system-status {
      display: flex;
      align-items: center;
      font-size: 13px;
      color: var(--text-secondary);
    }

    .time-display {
      font-family: 'Orbitron', monospace;
      font-size: 18px;
      color: var(--accent-cyan);
      letter-spacing: 2px;
      background: rgba(0, 136, 255, 0.08);
      padding: 6px 18px;
      border: 1px solid var(--border-color);
      border-radius: 4px;
    }

    /* ---- 主体 ---- */
    .main-content {
      flex: 1;
      padding: 20px 30px;
      overflow: auto;
    }

    /* ---- 底部栏 ---- */
    .footer {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 8px 30px;
      background: rgba(10, 14, 26, 0.95);
      border-top: 1px solid var(--border-color);
      font-size: 11px;
      color: var(--text-secondary);
      letter-spacing: 1px;
      z-index: 10;
    }

    .footer-left {
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .sep {
      color: var(--border-color);
    }

    .online-text {
      color: var(--success-green);
    }
  `]
})
export class AppComponent {
  currentTime: string = '';

  ngOnInit() {
    this.updateTime();
    setInterval(() => this.updateTime(), 1000);
  }

  updateTime() {
    const now = new Date();
    this.currentTime = now.toLocaleTimeString('zh-CN', { hour12: false });
  }
}
