import { Component, OnInit } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { FacePerson } from '../../services/face.service';

interface GaitCandidate {
  id: string;
  path: string;
  ts: string;
  bbox: number[];
  associated: boolean;
  associated_person_id?: number;
}

@Component({
  selector: 'app-gait-link',
  templateUrl: './gait-link.component.html',
  styleUrls: ['./gait-link.component.css']
})
export class GaitLinkComponent implements OnInit {
  candidates: GaitCandidate[] = [];
  persons: FacePerson[] = [];
  loading: boolean = false;
  selectedCandidate: GaitCandidate | null = null;
  selectedPersonId: number | null = null;
  toast: { msg: string; type: 'ok' | 'err' } | null = null;

  constructor(private http: HttpClient) {}

  ngOnInit(): void {
    this.loadCandidates();
    this.loadPersons();
  }

  loadCandidates(): void {
    this.http.get<{ code: number; data: GaitCandidate[] }>('/api/gait/candidates?limit=9')
      .subscribe({
        next: res => { if (res.code === 0) this.candidates = res.data; },
        error: () => this.showToast('加载步态候选失败', 'err')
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

  getCandidateUrl(candidate: GaitCandidate): string {
    return `/api/gait/candidates/${candidate.id}/photo`;
  }

  selectCandidate(candidate: GaitCandidate): void {
    if (candidate.associated) return;
    this.selectedCandidate = candidate;
    this.selectedPersonId = null;
  }

  associate(): void {
    if (!this.selectedCandidate || !this.selectedPersonId) return;
    this.loading = true;
    this.http.post<{ code: number; message: string }>('/api/gait/associate', {
      crop_id: this.selectedCandidate.id,
      person_id: Number(this.selectedPersonId)
    }).subscribe({
      next: res => {
        this.loading = false;
        if (res.code === 0) {
          this.showToast(res.message, 'ok');
          this.selectedCandidate = null;
          this.loadCandidates();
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
