import { Component, OnInit, OnDestroy } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { FacePerson } from '../../services/face.service';

interface SupervisedStatus {
  state: string;
  error: string;
  source_desc: string;
  frame_idx: number;
  n_tracks: number;
  n_samples: number;
  elapsed: number;
}

interface SampleCard {
  id: string;
  tid: number;
  ts: string;
  face: { name: string | null; sim: number; det: number };
  reid: { name: string | null; sim: number; n: number };
  gait: { name: string | null; sim: number; n: number };
  associated: { [kind: string]: number };
}

interface QuickOption {
  date: string;
  window: string;
  label: string;
}

@Component({
  selector: 'app-supervised-training',
  templateUrl: './supervised-training.component.html',
  styleUrls: ['./supervised-training.component.css']
})
export class SupervisedTrainingComponent implements OnInit, OnDestroy {
  status: SupervisedStatus | null = null;
  samples: SampleCard[] = [];
  persons: FacePerson[] = [];
  quickOptions: QuickOption[] = [];
  customDate = '';
  customWindow = 'evening';
  customStartTime = '10:00';
  customEndTime = '10:20';
  selectedPerson: { [key: string]: number | null } = {};
  toast: { msg: string; type: 'ok' | 'err' } | null = null;
  streamTick = 0;

  private pollTimer: any = null;

  constructor(private http: HttpClient) {}

  ngOnInit(): void {
    this.buildQuickOptions();
    this.loadPersons();
    this.refresh();
    this.pollTimer = setInterval(() => this.refresh(), 2000);
  }

  ngOnDestroy(): void {
    if (this.pollTimer) clearInterval(this.pollTimer);
  }

  /** 最近 3 个工作日 × 早/晚 快捷选项（新→旧） */
  buildQuickOptions(): void {
    const days: string[] = [];
    const d = new Date();
    while (days.length < 3) {
      if (d.getDay() >= 1 && d.getDay() <= 5) {
        days.push(d.toISOString().slice(0, 10));
      }
      d.setDate(d.getDate() - 1);
    }
    this.quickOptions = [];
    for (const day of days) {
      const label = day.slice(5);
      this.quickOptions.push({ date: day, window: 'morning', label: `${label} 早` });
      this.quickOptions.push({ date: day, window: 'evening', label: `${label} 晚` });
    }
  }

  loadPersons(): void {
    this.http.get<{ code: number; data: FacePerson[] }>('/api/faces')
      .subscribe({
        next: res => {
          if (res.code !== 0) return;
          // 显示全部人员（监督页是人工关联，无脸照人员也可选）；
          // 仅当名单真的变化时才更新，避免重建 DOM 关闭正在展开的下拉
          const next = res.data;
          if (JSON.stringify(next.map(p => p.id)) !==
              JSON.stringify(this.persons.map(p => p.id))) {
            this.persons = next;
          }
        }
      });
  }

  refresh(): void {
    this.loadPersons();   // 人员名单跟随轮询刷新（新增人员 2s 内可见）
    this.http.get<{ code: number; data: SupervisedStatus }>('/api/supervised/status')
      .subscribe({
        next: res => {
          if (res.code === 0) {
            const wasRunning = this.status?.state === 'running';
            this.status = res.data;
            if (this.status.state === 'running' && !wasRunning) {
              this.streamTick = Date.now();   // 新会话刷新 MJPEG
            }
          }
        }
      });
    this.http.get<{ code: number; data: SampleCard[] }>('/api/supervised/samples')
      .subscribe({
        next: res => { if (res.code === 0) this.samples = res.data; }
      });
  }

  start(date: string, window: string): void {
    const body: any = { date, window };
    if (window === 'custom') {
      body.start_time = this.customStartTime;
      body.end_time = this.customEndTime;
    }
    this.http.post<{ code: number; message: string }>('/api/supervised/start', body)
      .subscribe({
        next: res => {
          if (res.code === 0) {
            this.showToast('已开始拉流 ' + res.message, 'ok');
            this.streamTick = Date.now();
            this.refresh();
          } else {
            this.showToast(res.message, 'err');
          }
        },
        error: () => this.showToast('启动失败', 'err')
      });
  }

  stop(): void {
    this.http.post('/api/supervised/stop', {}).subscribe({
      next: () => { this.showToast('已停止', 'ok'); this.refresh(); }
    });
  }

  get streamUrl(): string {
    return `/api/supervised/stream?t=${this.streamTick}`;
  }

  photoUrl(s: SampleCard, kind: string): string {
    return `/api/supervised/samples/${s.id}/photo/${kind}`;
  }

  trackBySampleId(index: number, s: SampleCard): string {
    return s.id;
  }

  personName(personId: number): string {
    const p = this.persons.find(x => x.id === personId);
    return p ? p.name : `#${personId}`;
  }

  associate(s: SampleCard, kind: string): void {
    const key = `${s.id}_${kind}`;
    const pid = this.selectedPerson[key];
    if (!pid) {
      this.showToast('请先选择人员', 'err');
      return;
    }
    this.http.post<{ code: number; message: string }>('/api/supervised/associate',
      { sample_id: s.id, kind, person_id: pid })
      .subscribe({
        next: res => {
          this.showToast(res.message, res.code === 0 ? 'ok' : 'err');
          this.refresh();
        },
        error: () => this.showToast('关联失败', 'err')
      });
  }

  showToast(msg: string, type: 'ok' | 'err'): void {
    this.toast = { msg, type };
    setTimeout(() => { if (this.toast?.msg === msg) this.toast = null; }, 3000);
  }
}
