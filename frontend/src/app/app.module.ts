import { NgModule } from '@angular/core';
import { BrowserModule } from '@angular/platform-browser';
import { FormsModule } from '@angular/forms';
import { HttpClientModule } from '@angular/common/http';
import { RouterModule, Routes } from '@angular/router';

import { AppComponent } from './app.component';
import { DoorControlComponent } from './components/door-control/door-control.component';
import { DoorStreamComponent } from './components/door-stream/door-stream.component';
import { FaceManagementComponent } from './components/face-management/face-management.component';
import { LogViewerComponent } from './components/log-viewer/log-viewer.component';
import { ReidLinkComponent } from './components/reid-link/reid-link.component';
import { GaitLinkComponent } from './components/gait-link/gait-link.component';
import { SupervisedTrainingComponent } from './components/supervised-training/supervised-training.component';

const routes: Routes = [
  { path: '', component: DoorControlComponent },
  { path: 'door-stream', component: DoorStreamComponent },
  { path: 'faces', component: FaceManagementComponent },
  { path: 'reid-link', component: ReidLinkComponent },
  { path: 'gait-link', component: GaitLinkComponent },
  { path: 'supervised', component: SupervisedTrainingComponent },
  { path: 'logs', component: LogViewerComponent },
  { path: '**', redirectTo: '' }
];

@NgModule({
  declarations: [
    AppComponent,
    DoorControlComponent,
    DoorStreamComponent,
    FaceManagementComponent,
    LogViewerComponent,
    ReidLinkComponent,
    GaitLinkComponent,
    SupervisedTrainingComponent
  ],
  imports: [
    BrowserModule,
    FormsModule,
    HttpClientModule,
    RouterModule.forRoot(routes, { useHash: true })
  ],
  providers: [],
  bootstrap: [AppComponent]
})
export class AppModule { }
