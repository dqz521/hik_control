import { Component, OnInit } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { FacePerson } from '../../services/face.service';

interface BodyCrop {
  id: string;
  path: string;
  ts: string;
  conf: number;
  bbox: number[];
  associated: boolean;
  associated_person_id?: number;
}

@Component({
  selector: 'app-reid-link',
  templateUrl: './reid-link.component.html',
  styleUrls: ['./reid-link.component.css']
})
export class ReidLinkComponent implements OnInit {
  crops: BodyCrop[] = [];
  persons: FacePerson[] = [];
  loading: boolean = false;
  selectedCrop: BodyCrop | null = null;
  selectedPersonId: number | null = null;
  toast: { msg: string; type: 'ok' | 'err' } | null = null;

  constructor(private http: HttpClient) {}

  ngOnInit(): void {
    this.loadCrops();
    this.loadPersons();
  }

  loadCrops(): void {
    this.http.get<{ code: number; data: BodyCrop[] }>('/api/reid/body-crops?limit=9')
      .subscribe({
        next: res => { if (res.code === 0) this.crops = res.data; },
        error: () => this.showToast('加载截图失败', 'err')
      });
  }

  loadPersons(): void {
    this.http.get<{ code: number; data: FacePerson[] }>('/api/faces')
      .subscribe({
        next: res => {
          if (res.code === 0) this.persons = res.data.filter(p => p.has_face > 0);
        }
      });
  }

  getCropUrl(crop: BodyCrop): string {
    return `/api/reid/body-crops/${crop.id}/photo`;
  }

  selectCrop(crop: BodyCrop): void {
    if (crop.associated) return;
    this.selectedCrop = crop;
    this.selectedPersonId = null;
  }

  associate(): void {
    if (!this.selectedCrop || !this.selectedPersonId) return;
    this.loading = true;
    this.http.post<{ code: number; message: string }>('/api/reid/associate', {
      crop_id: this.selectedCrop.id,
      person_id: Number(this.selectedPersonId)
    }).subscribe({
      next: res => {
        this.loading = false;
        if (res.code === 0) {
          this.showToast(res.message, 'ok');
          this.selectedCrop = null;
          this.loadCrops();
        } else {
          this.showToast(res.message, 'err');
        }
      },
      error: () => {
        this.loading = false;
        this.showToast('关联失败', 'err');
      }
    });
  }

  formatTime(ts: string): string {
    const d = new Date(ts);
    return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  }

  showToast(msg: string, type: 'ok' | 'err'): void {
    this.toast = { msg, type };
    setTimeout(() => this.toast = null, 3000);
  }
}
