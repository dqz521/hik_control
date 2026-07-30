import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, interval } from 'rxjs';
import { switchMap, startWith } from 'rxjs/operators';
import { io, Socket } from 'socket.io-client';

export interface DoorStatus {
  door_id: string;
  door_name: string;
  is_open: boolean;
  last_action: string | null;
  last_action_time: string | null;
  camera_url: string;
  visual_detected?: boolean;
  visual_confidence?: number;
  scores?: {
    seam: number;
    motion: number;
    diff: number;
    variance: number;
    edge: number;
    panel: number;
    night: number;
  };
}

export interface ApiResponse<T> {
  code: number;
  message: string;
  data: T;
}

export interface DoorStats {
  today: number;
  today_total: number;
  hourly_today: { [hour: string]: number };
  week: { [date: string]: number };
  total?: number;
}

export interface DoorOpenRecord {
  id: number;
  event_type: string;
  timestamp: string;
  confidence: number;
  snapshot_path: string | null;
}

export interface LiveDetection {
  name: string | null;
  person_id: number | null;
  similarity: number | null;
  det_score: number;
  has_face: boolean;
  face_live: boolean;
  face_last_seen: string | null;
  pose_kp_count: number;
  pose_desc: string;
  direction: string | null;
  zone: string | null;
  track_id: number | null;
  timestamp: string | null;
  door: {
    visual_detected: boolean;
    visual_confidence: number;
  };
}

export interface DailyPeopleStats {
  total_enter: number;
  total_exit: number;
  current_inside: number;
  peak_inside: number;
}

@Injectable({ providedIn: 'root' })
export class DoorService {
  private socket: Socket;
  private baseUrl = '';

  constructor(private http: HttpClient) {
    this.socket = io(this.baseUrl, {
      transports: ['websocket', 'polling'],
      autoConnect: false
    });
  }

  /** 获取门禁状态 */
  getDoorStatus(): Observable<ApiResponse<DoorStatus>> {
    return this.http.get<ApiResponse<DoorStatus>>('/api/door/status');
  }

  /** 开门 */
  openDoor(): Observable<ApiResponse<DoorStatus>> {
    return this.http.post<ApiResponse<DoorStatus>>('/api/door/open', {});
  }

  /** 关门 */
  closeDoor(): Observable<ApiResponse<DoorStatus>> {
    return this.http.post<ApiResponse<DoorStatus>>('/api/door/close', {});
  }

  /** 切换门状态 */
  toggleDoor(): Observable<ApiResponse<DoorStatus>> {
    return this.http.post<ApiResponse<DoorStatus>>('/api/door/toggle', {});
  }

  /** 获取开关门统计 */
  getDoorStats(): Observable<ApiResponse<DoorStats>> {
    return this.http.get<ApiResponse<DoorStats>>('/api/door/stats');
  }

  /** 获取最近 N 次开门记录 */
  getRecentOpens(limit: number = 10): Observable<ApiResponse<DoorOpenRecord[]>> {
    return this.http.get<ApiResponse<DoorOpenRecord[]>>(`/api/door/recent-opens?limit=${limit}`);
  }

  /** 获取开门截图 URL */
  getSnapshotUrl(eventId: number): string {
    return `/api/door/snapshot/${eventId}?t=${Date.now()}`;
  }

  /** 获取监控画面URL（带随机参数防缓存） */
  getCameraUrl(): string {
    return `/api/camera/live?t=${Date.now()}`;
  }

  /** 获取实时识别数据 */
  getLiveDetection(): Observable<ApiResponse<LiveDetection>> {
    return this.http.get<ApiResponse<LiveDetection>>('/api/detection/live');
  }

  /** 获取实时人脸照片URL */
  getLiveFaceUrl(): string {
    return `/api/detection/face.jpg?t=${Date.now()}`;
  }

  /** 连接WebSocket */
  connectSocket(): Socket {
    if (!this.socket.connected) {
      this.socket.connect();
    }
    return this.socket;
  }

  /** 断开WebSocket */
  disconnectSocket(): void {
    if (this.socket.connected) {
      this.socket.disconnect();
    }
  }

  /** 监听门禁状态变化 */
  onDoorStateChanged(): Observable<DoorStatus> {
    return new Observable(subscriber => {
      this.socket.on('door_state_changed', (data: DoorStatus) => {
        subscriber.next(data);
      });
      return () => {
        this.socket.off('door_state_changed');
      };
    });
  }

  /** 获取今日人员统计（累计进入/离开/在内/峰值） */
  getDailyPeopleStats(): Observable<ApiResponse<DailyPeopleStats>> {
    return this.http.get<ApiResponse<DailyPeopleStats>>('/api/personnel/daily-stats');
  }
}
