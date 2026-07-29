import { NgModule } from '@angular/core';
import { BrowserModule } from '@angular/platform-browser';
import { FormsModule } from '@angular/forms';
import { HttpClientModule } from '@angular/common/http';
import { RouterModule, Routes } from '@angular/router';

import { AppComponent } from './app.component';
import { DoorControlComponent } from './components/door-control/door-control.component';
import { DoorStreamComponent } from './components/door-stream/door-stream.component';
import { FaceManagementComponent } from './components/face-management/face-management.component';

const routes: Routes = [
  { path: '', component: DoorControlComponent },
  { path: 'door-stream', component: DoorStreamComponent },
  { path: 'faces', component: FaceManagementComponent },
  { path: '**', redirectTo: '' }
];

@NgModule({
  declarations: [
    AppComponent,
    DoorControlComponent,
    DoorStreamComponent,
    FaceManagementComponent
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
