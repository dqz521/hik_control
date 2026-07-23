import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';

export interface DeviceEvent {
  serial_no: number;
  time: string;
  minor: number;
  event_desc: string;
  category: 'pass' | 'stranger' | 'door_op' | 'other';
  name: string;
  employee_no: string;
  card_no: string;
  door_no: number;
  user_type: string;
}

export interface DevicePerson {
  employee_no: string;
  name: string;
  user_type: string;
  num_of_face: number;
  num_of_card: number;
  num_of_fp: number;
  valid: boolean;
  door_right: string;
}

export interface PersonnelStats {
  date: string;
  total_enter: number;
  total_exit: number;
  peak_inside: number;
  current_inside: number;
}

export interface ApiResponse<T> {
  code: number;
  message: string;
  data: T;
}

@Injectable({ providedIn: 'root' })
export class PersonService {
  constructor(private http: HttpClient) {}

  /** 获取设备事件列表 */
  getDeviceEvents(limit: number = 50, category?: string): Observable<ApiResponse<DeviceEvent[]>> {
    let url = `/api/device/events?limit=${limit}`;
    if (category) url += `&category=${category}`;
    return this.http.get<ApiResponse<DeviceEvent[]>>(url);
  }

  /** 获取设备端已注册人员 */
  getDevicePersons(): Observable<ApiResponse<DevicePerson[]>> {
    return this.http.get<ApiResponse<DevicePerson[]>>('/api/device/persons');
  }

  /** 获取设备端陌生人记录 */
  getDeviceStrangers(limit: number = 50): Observable<ApiResponse<DeviceEvent[]>> {
    return this.http.get<ApiResponse<DeviceEvent[]>>(`/api/device/strangers?limit=${limit}`);
  }

  /** 刷新设备人员列表 */
  refreshDeviceData(): Observable<ApiResponse<any>> {
    return this.http.post<ApiResponse<any>>('/api/device/refresh', {});
  }

  /** 获取人员统计（视觉追踪） */
  getStats(date?: string): Observable<ApiResponse<PersonnelStats>> {
    let url = '/api/personnel/stats';
    if (date) url += `?date=${date}`;
    return this.http.get<ApiResponse<PersonnelStats>>(url);
  }

  /** 获取当前在内人员（视觉追踪） */
  getInsidePersons(): Observable<ApiResponse<any>> {
    return this.http.get<ApiResponse<any>>('/api/personnel/inside');
  }
}
