import { Component, OnInit, OnDestroy } from '@angular/core';
import { DoorStreamService, CaptureCandidate, DevicePerson } from '../../services/door-stream.service';
import { FaceService, FacePerson } from '../../services/face.service';

@Component({
  selector: 'app-door-stream',
  templateUrl: './door-stream.component.html',
  styleUrls: ['./door-stream.component.css']
})
export class DoorStreamComponent implements OnInit, OnDestroy {
  streamUrl = '';
  deviceConnected = false;
  deviceIp = '';
  deviceModel = '';
  autoCapture = true;

  candidates: CaptureCandidate[] = [];
  devicePersons: DevicePerson[] = [];
  pulling = false;
  loading = false;

  // 注册表单
  enrollTarget: CaptureCandidate | null = null;
  enrollName = '';
  enrollDept = '';
  enrollNameSelect = '';              // 下拉选择值
  unregisteredPersons: FacePerson[] = [];  // 未注册人脸的人员

  toast: { msg: string; type: 'ok' | 'err' } | null = null;
  refreshInterval: any;

  constructor(private svc: DoorStreamService, private faceSvc: FaceService) {}

  ngOnInit(): void {
    this.streamUrl = this.svc.getStreamUrl();
    this.checkStatus();
    this.loadCandidates();
    this.refreshInterval = setInterval(() => {
      this.checkStatus();
      this.loadCandidates();
    }, 5000);
  }

  ngOnDestroy(): void {
    if (this.refreshInterval) clearInterval(this.refreshInterval);
  }

  checkStatus(): void {
    this.svc.getStatus().subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.deviceConnected = res.data.connected;
          this.deviceIp = res.data.device_ip;
          this.deviceModel = res.data.device_model;
          this.autoCapture = res.data.auto_capture;
        }
      }
    });
  }

  loadCandidates(): void {
    this.svc.getCandidates().subscribe({
      next: (res) => {
        if (res.code === 0) this.candidates = res.data;
      }
    });
  }

  openEnroll(c: CaptureCandidate): void {
    this.enrollTarget = c;
    this.enrollName = '';
    this.enrollDept = '';
    this.enrollNameSelect = '';
    this.loadUnregisteredPersons();
  }

  /** 加载未注册人脸的人员（has_embedding=0）*/
  loadUnregisteredPersons(): void {
    this.faceSvc.getPersons().subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.unregisteredPersons = res.data.filter(p => !p.has_embedding);
        }
      }
    });
  }

  /** 下拉选择人员 */
  onSelectPerson(): void {
    if (!this.enrollNameSelect) {
      return;  // 选了"手动输入"
    }
    const p = this.unregisteredPersons.find(x => x.name === this.enrollNameSelect);
    if (p) {
      this.enrollName = p.name;
      this.enrollDept = p.department || '';
    }
  }

  closeEnroll(): void {
    this.enrollTarget = null;
  }

  doEnroll(): void {
    if (!this.enrollTarget || !this.enrollName.trim()) return;
    this.loading = true;
    this.svc.enroll(this.enrollTarget.id, this.enrollName.trim(), this.enrollDept).subscribe({
      next: (res) => {
        this.loading = false;
        if (res.code === 0) {
          this.showToast(res.message, 'ok');
          this.enrollTarget = null;
          this.loadCandidates();
        } else {
          this.showToast(res.message, 'err');
        }
      },
      error: () => {
        this.loading = false;
        this.showToast('请求失败', 'err');
      }
    });
  }

  deleteCandidate(c: CaptureCandidate): void {
    this.svc.deleteCandidate(c.id).subscribe(() => this.loadCandidates());
  }

  pullPersons(): void {
    this.pulling = true;
    this.svc.pullPersons().subscribe({
      next: (res) => {
        this.pulling = false;
        if (res.code === 0) {
          this.devicePersons = res.data;
          this.showToast(res.message, 'ok');
        } else {
          this.showToast(res.message, 'err');
        }
      },
      error: () => {
        this.pulling = false;
        this.showToast('拉取失败', 'err');
      }
    });
  }

  syncToFacedb(): void {
    if (this.devicePersons.length === 0) {
      this.showToast('请先拉取人员', 'err');
      return;
    }
    this.loading = true;
    this.svc.syncToFacedb(this.devicePersons).subscribe({
      next: (res) => {
        this.loading = false;
        this.showToast(res.message, res.code === 0 ? 'ok' : 'err');
      },
      error: () => {
        this.loading = false;
        this.showToast('同步失败', 'err');
      }
    });
  }

  getPhotoUrl(c: CaptureCandidate): string {
    return this.svc.getPhotoUrl(c.photo_path);
  }

  showToast(msg: string, type: 'ok' | 'err'): void {
    this.toast = { msg, type };
    setTimeout(() => this.toast = null, 3000);
  }
}
