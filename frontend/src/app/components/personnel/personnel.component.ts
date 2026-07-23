import { Component, OnInit, OnDestroy } from '@angular/core';
import { PersonService, DeviceEvent, DevicePerson, PersonnelStats } from '../../services/person.service';
import { Subscription, interval } from 'rxjs';

@Component({
  selector: 'app-personnel',
  templateUrl: './personnel.component.html',
  styleUrls: ['./personnel.component.css']
})
export class PersonnelComponent implements OnInit, OnDestroy {
  // 设备事件
  passEvents: DeviceEvent[] = [];
  strangerEvents: DeviceEvent[] = [];
  allEvents: DeviceEvent[] = [];

  // 设备端已注册人员
  devicePersons: DevicePerson[] = [];

  // 统计
  stats: PersonnelStats | null = null;

  // 当前标签页
  activeTab: 'pass' | 'persons' | 'strangers' = 'pass';

  // 通知
  notification: { message: string; type: 'success' | 'error' | 'info' } | null = null;

  // 时间
  currentTime = '';

  // 刷新中
  refreshing = false;

  private refreshSub!: Subscription;
  private timeSub!: Subscription;

  constructor(private personService: PersonService) {}

  ngOnInit(): void {
    this.loadAll();
    this.refreshSub = interval(10000).subscribe(() => {
      this.loadPassEvents();
      this.loadStrangerEvents();
    });
    this.timeSub = interval(1000).subscribe(() => {
      this.currentTime = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    });
  }

  ngOnDestroy(): void {
    if (this.refreshSub) this.refreshSub.unsubscribe();
    if (this.timeSub) this.timeSub.unsubscribe();
  }

  loadAll(): void {
    this.loadPassEvents();
    this.loadStrangerEvents();
    this.loadDevicePersons();
    this.loadStats();
  }

  loadPassEvents(): void {
    this.personService.getDeviceEvents(50, 'pass').subscribe({
      next: (res) => {
        if (res.code === 0) this.passEvents = res.data;
      }
    });
  }

  loadStrangerEvents(): void {
    this.personService.getDeviceStrangers(50).subscribe({
      next: (res) => {
        if (res.code === 0) this.strangerEvents = res.data;
      }
    });
  }

  loadDevicePersons(): void {
    this.personService.getDevicePersons().subscribe({
      next: (res) => {
        if (res.code === 0) this.devicePersons = res.data;
      }
    });
  }

  loadStats(): void {
    this.personService.getStats().subscribe({
      next: (res) => {
        if (res.code === 0) this.stats = res.data;
      }
    });
  }

  /** 刷新设备人员列表 */
  refreshPersons(): void {
    this.refreshing = true;
    this.personService.refreshDeviceData().subscribe({
      next: (res) => {
        this.refreshing = false;
        if (res.code === 0) {
          this.showNotification('人员列表已刷新', 'success');
          this.loadDevicePersons();
        } else {
          this.showNotification(res.message, 'error');
        }
      },
      error: () => {
        this.refreshing = false;
        this.showNotification('刷新失败', 'error');
      }
    });
  }

  /** 格式化时间 */
  formatTime(timeStr: string): string {
    if (!timeStr) return '--';
    // ISO 格式 2026-07-23T16:38:34+08:00 → 07-23 16:38:34
    try {
      return timeStr.slice(5, 19).replace('T', ' ');
    } catch {
      return timeStr;
    }
  }

  /** 获取事件类别颜色 */
  getCategoryColor(category: string): string {
    switch (category) {
      case 'pass': return '#00cc66';
      case 'stranger': return '#ff6644';
      case 'door_op': return '#00ccff';
      default: return '#8899aa';
    }
  }

  /** 获取事件类别标签 */
  getCategoryLabel(category: string): string {
    switch (category) {
      case 'pass': return '通行';
      case 'stranger': return '陌生人';
      case 'door_op': return '门操作';
      default: return '其他';
    }
  }

  /** 显示通知 */
  showNotification(message: string, type: 'success' | 'error' | 'info'): void {
    this.notification = { message, type };
    setTimeout(() => { this.notification = null; }, 3000);
  }
}
