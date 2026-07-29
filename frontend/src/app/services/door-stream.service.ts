import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';

export interface CaptureCandidate {
  id: number;
  photo_path: string;
  det_score: number;
  time: string;
  enrolled: boolean;
  enrolled_as: string | null;
}

export interface DevicePerson {
  employee_no: string;
  name: string;
  user_type: string;
  face_count: number;
  card_count: number;
  valid: boolean;
}

export interface ApiResponse<T> {
  code: number;
  data: T;
  message: string;
}

@Injectable({ providedIn: 'root' })
export class DoorStreamService {
  constructor(private http: HttpClient) {}

  getStreamUrl(): string {
    return '/api/door-capture/stream';
  }

  getStatus(): Observable<ApiResponse<any>> {
    return this.http.get<ApiResponse<any>>('/api/door-capture/status');
  }

  getCandidates(): Observable<ApiResponse<CaptureCandidate[]>> {
    return this.http.get<ApiResponse<CaptureCandidate[]>>('/api/door-capture/candidates');
  }

  enroll(candidateId: number, name: string, department: string): Observable<ApiResponse<null>> {
    return this.http.post<ApiResponse<null>>('/api/door-capture/enroll', {
      candidate_id: candidateId, name, department
    });
  }

  deleteCandidate(id: number): Observable<ApiResponse<null>> {
    return this.http.delete<ApiResponse<null>>(`/api/door-capture/candidates/${id}`);
  }

  pullPersons(): Observable<ApiResponse<DevicePerson[]>> {
    return this.http.post<ApiResponse<DevicePerson[]>>('/api/door-capture/pull-persons', {});
  }

  syncToFacedb(persons: DevicePerson[]): Observable<ApiResponse<{ created: number; skipped: number }>> {
    return this.http.post<ApiResponse<{ created: number; skipped: number }>>('/api/door-capture/sync-to-facedb', { persons });
  }

  getPhotoUrl(photoPath: string): string {
    const filename = photoPath.split('/').pop() || '';
    return `/api/door-capture/photo/${filename}`;
  }
}
