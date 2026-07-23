import { Component, OnDestroy, OnInit, AfterViewInit } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { DoorService, DoorStatus, DoorStats, DoorOpenRecord } from '../../services/door.service';
import { PersonService } from '../../services/person.service';
import { Subscription } from 'rxjs';
import { Socket } from 'socket.io-client';

declare var Chart: any;

@Component({
  selector: 'app-door-control',
  templateUrl: './door-control.component.html',
  styleUrls: ['./door-control.component.css']
})
export class DoorControlComponent implements OnInit, OnDestroy, AfterViewInit {
  doorStatus: DoorStatus | null = null;
  loading = false;
  cameraUrl: string = '';
  cameraRefreshInterval: any;
  statusSubscription: Subscription | null = null;
  socketConnection: Socket | null = null;
  systemConnected = false;

  // 摄像头状态
  rtspConnected = false;
  cameraStreamUrl = '/api/camera/stream';
  cameraDebugUrl = '/api/camera/debug/stream';
  streamMode: 'mjpeg' | 'snapshot' = 'mjpeg';
  showDebugView = false;

  // 海康门禁设备状态
  hikDeviceConnected = false;

  // 视觉检测状态
  visualDetected = false;
  visualConfidence = 0;
  detectionEnabled = true;

  // 七项子评分（含夜晚模式标识）
  scores: { [key: string]: number; seam: number; motion: number; diff: number; variance: number; edge: number; panel: number; night: number } = {
    seam: 0, motion: 0, diff: 0, variance: 0, edge: 0, panel: 0, night: 0
  };
  scoreLabels: { [key: string]: string } = {
    seam: '黑线', panel: '门扇', motion: '运动', diff: '差异', variance: '方差', edge: '边缘', night: '夜间'
  };
  scoreKeys: string[] = ['seam', 'panel', 'motion', 'diff', 'variance', 'edge', 'night'];

  // 人员进出日志（来自门禁设备）
  accessLogs: Array<{ name: string; event_desc: string; time: string; category: string }> = [];

  // 人员统计
  personnelStats: any = null;

  // 统计数据
  doorStats: DoorStats | null = null;
  todayOpens: number = 0;
  chartInstance: any = null;

  // 最近开门记录
  recentOpens: DoorOpenRecord[] = [];
  selectedSnapshot: { id: number; url: string } | null = null;
  totalOpens: number = 0;

  constructor(private doorService: DoorService, private personService: PersonService, private http: HttpClient) {}

  ngOnInit(): void {
    this.refreshCamera();
    this.checkCameraStatus();
    setInterval(() => this.checkCameraStatus(), 30000);
    this.loadDoorStatus();
    this.loadStats();
    this.loadRecentOpens();
    this.loadPersonnelStats();
    this.loadPersonnelLogs();
    setInterval(() => { this.loadPersonnelStats(); this.loadPersonnelLogs(); }, 5000);

    // WebSocket
    this.socketConnection = this.doorService.connectSocket();
    this.socketConnection.on('door_state_changed', (data: DoorStatus) => {
      this.updateDoorStatus(data);
    });
    this.socketConnection.on('door_stats_changed', (data: DoorStats) => {
      this.doorStats = data;
      this.todayOpens = data.today_total || 0;
      this.totalOpens = data.total || 0;
      this.updateChart(data);
      // 统计数据变化时刷新最近开门记录
      this.loadRecentOpens();
    });

    this.systemConnected = true;
  }

  ngAfterViewInit(): void {
    setTimeout(() => this.initChart(), 500);
  }

  ngOnDestroy(): void {
    if (this.cameraRefreshInterval) clearInterval(this.cameraRefreshInterval);
    if (this.chartInstance) this.chartInstance.destroy();
    this.doorService.disconnectSocket();
  }

  /** 加载统计数据 */
  loadStats(): void {
    this.doorService.getDoorStats().subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.doorStats = res.data;
          this.todayOpens = res.data.today_total || 0;
          this.totalOpens = res.data.total || 0;
          this.updateChart(res.data);
        }
      }
    });
  }

  /** 加载最近开门记录 */
  loadRecentOpens(): void {
    this.doorService.getRecentOpens(10).subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.recentOpens = res.data;
        }
      }
    });
  }

  /** 加载人员统计 */
  loadPersonnelStats(): void {
    this.personService.getStats().subscribe({
      next: (res: any) => {
        if (res.code === 0) this.personnelStats = res.data;
      }
    });
  }

  /** 加载人员进出日志（门禁设备事件） */
  loadPersonnelLogs(): void {
    this.http.get<any>('/api/device/events?limit=10&category=pass').subscribe({
      next: (res) => {
        if (res.code === 0) this.accessLogs = res.data || [];
      }
    });
  }

  /** 查看开门截图 */
  viewSnapshot(record: DoorOpenRecord): void {
    if (record.snapshot_path) {
      this.selectedSnapshot = {
        id: record.id,
        url: this.doorService.getSnapshotUrl(record.id)
      };
    }
  }

  /** 关闭截图弹窗 */
  closeSnapshot(): void {
    this.selectedSnapshot = null;
  }

  /** 初始化折线图 */
  initChart(): void {
    const canvas = document.getElementById('weeklyChart') as HTMLCanvasElement;
    if (!canvas) return;
    if (this.chartInstance) this.chartInstance.destroy();

    this.chartInstance = new Chart(canvas, {
      type: 'line',
      data: {
        labels: [],
        datasets: [{
          label: '开门次数',
          data: [],
          borderColor: '#00ccff',
          backgroundColor: 'rgba(0,204,255,0.1)',
          fill: true,
          tension: 0.3,
          pointBackgroundColor: '#00ccff',
          pointRadius: 3,
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: '#8899aa', font: { size: 10 } }, grid: { color: 'rgba(255,255,255,0.05)' } },
          y: { ticks: { color: '#8899aa', font: { size: 10 }, stepSize: 1 }, grid: { color: 'rgba(255,255,255,0.05)' }, beginAtZero: true }
        }
      }
    });
  }

  /** 更新图表数据 */
  updateChart(data: DoorStats): void {
    if (!this.chartInstance) { this.initChart(); return; }
    if (!this.chartInstance || !data.week) return;
    const dates = Object.keys(data.week).sort();
    const displayDates = dates.map(d => d.slice(5)); // MM-DD
    const values = dates.map(d => data.week[d]);
    this.chartInstance.data.labels = displayDates;
    this.chartInstance.data.datasets[0].data = values;
    this.chartInstance.update();
  }

  // ... 其余方法保持不变 ...

  /** 检查摄像头连接状态 */
  checkCameraStatus(): void {
    this.http.get<any>('/api/camera/status').subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.rtspConnected = res.data.rtsp_connected;
          // 视觉检测状态
          if (res.data.visual_detection) {
            this.visualDetected = res.data.visual_detection.door_detected_open;
            this.visualConfidence = res.data.visual_detection.confidence;
          }
        }
      },
      error: () => {
        this.rtspConnected = false;
      }
    });

    // 同时检查海康门禁设备连接状态
    this.http.get<any>('/api/health').subscribe({
      next: (res) => {
        if (res.door_device) {
          this.hikDeviceConnected = res.door_device.connected;
        }
      },
      error: () => {
        this.hikDeviceConnected = false;
      }
    });
  }

  /** 切换调试画面 */
  toggleDebugView(): void {
    this.showDebugView = !this.showDebugView;
  }

  /** 重置视觉检测校准 */
  resetDetector(): void {
    this.http.post<any>('/api/door/detector/reset', {}).subscribe({
      next: (res) => {
        // reset detector
      }
    });
  }

  /** 获取当前播放的流 URL */
  get currentStreamUrl(): string {
    if (this.streamMode === 'snapshot') return this.cameraUrl;
    return this.showDebugView ? this.cameraDebugUrl : this.cameraStreamUrl;
  }

  /** 每秒轮询最新评分 */
  pollScores(): void {
    this.doorService.getDoorStatus().subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.updateDoorStatus(res.data);
        }
      }
    });
  }

  /** 刷新监控画面 */
  refreshCamera(): void {
    this.cameraUrl = this.doorService.getCameraUrl();
  }

  /** 切换视频流模式 */
  toggleStreamMode(): void {
    this.streamMode = this.streamMode === 'mjpeg' ? 'snapshot' : 'mjpeg';
    if (this.streamMode === 'snapshot') {
      // 快照模式：启动定时刷新
      this.refreshCamera();
      this.cameraRefreshInterval = setInterval(() => {
        this.refreshCamera();
      }, 200);
    } else {
      // MJPEG 模式：停止轮询
      if (this.cameraRefreshInterval) {
        clearInterval(this.cameraRefreshInterval);
        this.cameraRefreshInterval = null;
      }
    }
  }

  /** 加载门禁状态 */
  loadDoorStatus(): void {
    this.loading = true;
    this.doorService.getDoorStatus().subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.updateDoorStatus(res.data);
        }
        this.loading = false;
      },
      error: () => {
        this.loading = false;
      }
    });
  }

  /** 开门 */
  openDoor(): void {
    this.loading = true;
    this.doorService.openDoor().subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.updateDoorStatus(res.data);
          // door opened
        } else {
          // door open failed
        }
        this.loading = false;
      },
      error: () => {
        // door request failed
        this.loading = false;
      }
    });
  }

  /** 关门 */
  closeDoor(): void {
    this.loading = true;
    this.doorService.closeDoor().subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.updateDoorStatus(res.data);
          // door closed
        } else {
          // door close failed
        }
        this.loading = false;
      },
      error: () => {
        // door close request failed
        this.loading = false;
      }
    });
  }

  /** 更新门禁状态 */
  private updateDoorStatus(status: DoorStatus): void {
    this.doorStatus = status;
    if (status.scores) {
      this.scores = status.scores;
    }
    if (status.visual_detected !== undefined) {
      this.visualDetected = status.visual_detected;
    }
    if (status.visual_confidence !== undefined) {
      this.visualConfidence = status.visual_confidence;
    }
  }

  /** 获取评分条颜色 */
  scoreColor(key: string, value: number): string {
    // seam/edge 高=关门(绿), motion/diff/variance/panel 高=开门(红)
    if (key === 'seam' || key === 'edge') {
      return value > 0.6 ? '#00e676' : value > 0.3 ? '#ff9100' : '#ff3d3d';
    }
    return value > 0.6 ? '#ff3d3d' : value > 0.3 ? '#ff9100' : '#00e676';
  }

  /** 格式化时间 */
  formatTime(timeStr: string | null | undefined): string {
    if (!timeStr) return '--';
    return timeStr;
  }
}
