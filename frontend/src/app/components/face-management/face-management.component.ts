import { Component, OnInit, OnDestroy } from '@angular/core';
import { FaceService, FacePerson } from '../../services/face.service';

@Component({
  selector: 'app-face-management',
  templateUrl: './face-management.component.html',
  styleUrls: ['./face-management.component.css']
})
export class FaceManagementComponent implements OnInit, OnDestroy {
  persons: FacePerson[] = [];
  loading = false;
  refreshInterval: any;

  // 添加人员表单
  showAddForm = false;
  newName = '';
  newDepartment = '';
  newPhone = '';

  // 文件上传
  uploadTarget: FacePerson | null = null;

  // 提示
  toast: { msg: string; type: 'ok' | 'err' } | null = null;

  constructor(private faceService: FaceService) {}

  ngOnInit(): void {
    this.loadPersons();
    this.refreshInterval = setInterval(() => this.loadPersons(), 15000);
  }

  ngOnDestroy(): void {
    if (this.refreshInterval) clearInterval(this.refreshInterval);
  }

  loadPersons(): void {
    this.faceService.getPersons().subscribe({
      next: (res) => {
        if (res.code === 0) this.persons = res.data;
      }
    });
  }

  addPerson(): void {
    if (!this.newName.trim()) return;
    this.loading = true;
    this.faceService.addPerson(this.newName.trim(), this.newDepartment, this.newPhone).subscribe({
      next: (res) => {
        this.loading = false;
        if (res.code === 0) {
          this.showToast('添加成功', 'ok');
          this.newName = '';
          this.newDepartment = '';
          this.newPhone = '';
          this.showAddForm = false;
          this.loadPersons();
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

  deletePerson(p: FacePerson): void {
    if (!confirm(`确认删除 ${p.name}？`)) return;
    this.faceService.deletePerson(p.id).subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.showToast('已删除', 'ok');
          this.loadPersons();
        }
      }
    });
  }

  onFileSelect(p: FacePerson, event: Event): void {
    const input = event.target as HTMLInputElement;
    if (!input.files || !input.files[0]) return;
    const file = input.files[0];
    this.loading = true;
    this.faceService.registerFace(p.id, file).subscribe({
      next: (res) => {
        this.loading = false;
        if (res.code === 0) {
          this.showToast(`${p.name} 人脸注册成功`, 'ok');
          this.loadPersons();
        } else {
          this.showToast(res.message, 'err');
        }
      },
      error: () => {
        this.loading = false;
        this.showToast('上传失败', 'err');
      }
    });
    input.value = '';
  }

  captureFace(p: FacePerson): void {
    this.loading = true;
    this.faceService.captureFace(p.id).subscribe({
      next: (res) => {
        this.loading = false;
        if (res.code === 0) {
          this.showToast(`${p.name} 人脸捕获成功`, 'ok');
          this.loadPersons();
        } else {
          this.showToast(res.message, 'err');
        }
      },
      error: () => {
        this.loading = false;
        this.showToast('捕获失败', 'err');
      }
    });
  }

  deleteFace(p: FacePerson): void {
    this.faceService.deleteFace(p.id).subscribe({
      next: (res) => {
        if (res.code === 0) {
          this.showToast('人脸已删除', 'ok');
          this.loadPersons();
        }
      }
    });
  }

  deleteSamples(p: FacePerson, type: 'face' | 'reid' | 'gait'): void {
    const label = { face: '人脸', reid: 'ReID', gait: '步态' }[type];
    if (!confirm(`确认删除 ${p.name} 的全部${label}样本？`)) return;
    this.faceService.deleteSamples(p.id, type).subscribe({
      next: (res) => {
        this.showToast(res.message || `${label}样本已删除`, res.code === 0 ? 'ok' : 'err');
        if (res.code === 0) this.loadPersons();
      },
      error: () => this.showToast('删除失败', 'err')
    });
  }

  onReidFileSelect(p: FacePerson, event: Event): void {
    const input = event.target as HTMLInputElement;
    if (!input.files || !input.files[0]) return;
    const file = input.files[0];
    this.loading = true;
    this.faceService.registerReid(p.id, file).subscribe({
      next: (res) => {
        this.loading = false;
        if (res.code === 0) {
          this.showToast(`${p.name} ReID 注册成功`, 'ok');
          this.loadPersons();
        } else {
          this.showToast(res.message, 'err');
        }
      },
      error: () => {
        this.loading = false;
        this.showToast('ReID 上传失败', 'err');
      }
    });
    input.value = '';
  }

  reExtract(): void {
    this.loading = true;
    this.faceService.reExtract().subscribe({
      next: (res) => {
        this.loading = false;
        this.showToast(res.message, res.code === 0 ? 'ok' : 'err');
        this.loadPersons();
      },
      error: () => {
        this.loading = false;
        this.showToast('请求失败', 'err');
      }
    });
  }

  getFaceUrl(p: FacePerson): string {
    return this.faceService.getFacePhotoUrl(p.id);
  }

  showToast(msg: string, type: 'ok' | 'err'): void {
    this.toast = { msg, type };
    setTimeout(() => this.toast = null, 3000);
  }
}
