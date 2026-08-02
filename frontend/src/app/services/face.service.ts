import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';

export interface FacePerson {
  id: number;
  name: string;
  department: string;
  phone: string;
  face_photo_path: string | null;
  is_active: number;
  has_face: number;
  has_embedding: number;
  face_count: number;
  reid_count: number;
  gait_count: number;
  created_at: string;
  updated_at: string;
}

export interface ApiResponse<T> {
  code: number;
  data: T;
  message: string;
}

@Injectable({ providedIn: 'root' })
export class FaceService {
  constructor(private http: HttpClient) {}

  getPersons(): Observable<ApiResponse<FacePerson[]>> {
    return this.http.get<ApiResponse<FacePerson[]>>('/api/faces');
  }

  addPerson(name: string, department: string, phone: string): Observable<ApiResponse<{ id: number }>> {
    return this.http.post<ApiResponse<{ id: number }>>('/api/personnel/known', {
      name, department, phone
    });
  }

  deletePerson(id: number): Observable<ApiResponse<null>> {
    return this.http.delete<ApiResponse<null>>(`/api/personnel/known/${id}`);
  }

  registerFace(personId: number, file: File): Observable<ApiResponse<null>> {
    const formData = new FormData();
    formData.append('person_id', personId.toString());
    formData.append('photo', file);
    return this.http.post<ApiResponse<null>>('/api/faces/register', formData);
  }

  captureFace(personId: number): Observable<ApiResponse<null>> {
    return this.http.post<ApiResponse<null>>(`/api/faces/capture/${personId}`, {});
  }

  deleteFace(personId: number): Observable<ApiResponse<null>> {
    return this.http.delete<ApiResponse<null>>(`/api/faces/${personId}`);
  }

  deleteSamples(personId: number, sampleType: 'face' | 'reid' | 'gait'): Observable<ApiResponse<null>> {
    return this.http.delete<ApiResponse<null>>(`/api/samples/${personId}/${sampleType}`);
  }

  getFacePhotoUrl(personId: number): string {
    return `/api/faces/photo/${personId}`;
  }

  reExtract(): Observable<ApiResponse<{ updated: number; failed: number }>> {
    return this.http.post<ApiResponse<{ updated: number; failed: number }>>('/api/faces/re-extract', {});
  }

  registerReid(personId: number, file: File): Observable<ApiResponse<null>> {
    const formData = new FormData();
    formData.append('person_id', personId.toString());
    formData.append('photo', file);
    return this.http.post<ApiResponse<null>>(`/api/faces/register-reid/${personId}`, formData);
  }
}
