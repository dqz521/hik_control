import { Component, OnDestroy, OnInit } from '@angular/core';
import { HttpClient } from '@angular/common/http';

@Component({
  selector: 'app-log-viewer',
  templateUrl: './log-viewer.component.html',
  styleUrls: ['./log-viewer.component.css']
})
export class LogViewerComponent implements OnInit, OnDestroy {
  lines: string[] = [];
  limit = 300;
  loading = false;
  autoRefresh = true;
  private timer?: ReturnType<typeof setInterval>;

  constructor(private http: HttpClient) {}

  ngOnInit(): void {
    this.load();
    this.timer = setInterval(() => {
      if (this.autoRefresh) this.load();
    }, 2000);
  }

  ngOnDestroy(): void {
    if (this.timer) clearInterval(this.timer);
  }

  load(): void {
    this.loading = true;
    this.http.get<{code: number; data: string[]}>('/api/logs/backend?limit=' + this.limit)
      .subscribe({
        next: res => {
          if (res.code === 0) this.lines = res.data;
          this.loading = false;
        },
        error: () => this.loading = false
      });
  }

  clearView(): void {
    this.lines = [];
  }

  trackLine(index: number): number {
    return index;
  }
}
