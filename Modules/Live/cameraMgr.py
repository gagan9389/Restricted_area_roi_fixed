from PyQt5.QtWidgets import (
    QDialog, QLabel, QVBoxLayout, QHBoxLayout, QWidget,
    QPushButton, QApplication, QFormLayout, QComboBox, QMessageBox
)
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
from PyQt5.QtCore import QThread
from PyQt5.QtGui import QPixmap
from PyQt5.QtCore import Qt
try:
    from PyQt5.QtCore import QUrl
    from PyQt5.QtMultimedia import QMediaPlayer, QMediaContent
except (ImportError, ModuleNotFoundError):
    QUrl = None
    QMediaPlayer = None
    QMediaContent = None
import traceback
import smtplib
import json
import os
import time
import threading
from playsound import playsound
import requests
from gui.ConfCamera import *
from Modules.Live.camera import *
from Modules.Live.ptz_tracker import (
    MultiPTZROITracker,
    parse_roi_entries,
    serialize_roi_entries,
)
from PyQt5.QtGui import QImage
from Modules.Live.displayCameraList import *
from Modules.Live.CountPopupDetatil import *
from Modules.Live.DisplayFrameAndObjInfo import *
from Modules.Live.CRUD_Operation import *
from Modules.Live.alert_popup import AlertPopupManager
from datetime import datetime
import cv2
import numpy as np
import io
from PIL import Image

"""
{
    "smtp_server": "smtp.gmail.com",
    "smtp_port": 587,
    "sender_email": "visionscairo487@gmail.com",
    "sender_password": "qaym mjxg fplg odrz",
    "recipient_email": "aditya1247828e@gmail.com"
}
"""


class TelegramSender(QThread):
    finished = pyqtSignal(bool)

    def __init__(self, token, chat_id, photo_path, caption):
        super().__init__()
        self.token = token
        self.chat_id = chat_id
        self.photo_path = photo_path
        self.caption = caption

    def run(self):
        try:
            if self.photo_path and os.path.exists(self.photo_path):
                url = f'https://api.telegram.org/bot{self.token}/sendPhoto'
                with open(self.photo_path, 'rb') as photo:
                    payload = {'chat_id': self.chat_id, 'caption': self.caption}
                    files = {'photo': photo}
                    resp = requests.post(url, data=payload, files=files, timeout=10)
                    self.finished.emit(resp.status_code == 200)
            else:
                msg_url = f'https://api.telegram.org/bot{self.token}/sendMessage'
                payload = {'chat_id': self.chat_id, 'text': self.caption}
                resp = requests.post(msg_url, data=payload, timeout=10)
                self.finished.emit(resp.status_code == 200)
        except Exception:
            self.finished.emit(False)


class SendEmail:
    def __init__(self, config_file, config_path=None):
        """
        Initialize with the path to mail.json and load configuration.
        """
        self.configData = config_file
        self.smtp_server = self.configData.get_smpt_server()
        self.smtp_port = self.configData.get_smpt_port()
        self.sender_email = self.configData.get_sender_email()
        self.sender_password = self.configData.get_sender_password()
        self.recipient_email = self.configData.get_recipient_email()

    def send_email(self, subject, body, attachments=[]):
        """
        Sends an email with the given subject and body.
        """
        try:
            msg = MIMEMultipart()
            msg["From"] = self.sender_email
            msg["To"] = self.recipient_email
            msg["Subject"] = subject
            msg.attach(MIMEText(body, "plain"))

            # Attach files
            for file_path in attachments:
                if file_path and os.path.exists(file_path):
                    with open(file_path, "rb") as f:
                        file_data = f.read()
                        file_name = os.path.basename(file_path)
                        attachment = MIMEApplication(file_data, Name=file_name)
                        attachment.add_header("Content-Disposition", "attachment", filename=file_name)
                        msg.attach(attachment)

            with smtplib.SMTP(self.smtp_server, self.smtp_port) as server:
                server.starttls()
                server.login(self.sender_email, self.sender_password)
                server.send_message(msg)

            print("Email sent successfully!")


        except smtplib.SMTPConnectError:
            print("Could not connect to SMTP server. Check your internet connection.")
        except smtplib.SMTPAuthenticationError:
            print("Authentication failed. Verify your email and password.")
        except smtplib.SMTPException as smtp_error:
            print(f"SMTP error: {smtp_error}")
        except Exception as e:
            print(f"Unexpected error while sending email: {e}")

    def send_message_email(self, subject, body, frame_path):
        """
        Sends an error email with the error message.
        """
        # message = f"Total bag stitched {message}"
        self.send_email(subject, body, [frame_path])


class DeleteLineDialog(QDialog):
    def __init__(self, camera_list, dbr=None, camera_roi_map=None):
        super(DeleteLineDialog, self).__init__()
        self.setWindowTitle("Remove ROI Line / Zone")
        self.setFixedWidth(380)
        self.camera_list = list(camera_list) if camera_list else []
        self.dbr = dbr
        self.camera_roi_map = camera_roi_map or {}

        if not self.camera_list and self.dbr is not None:
            try:
                rows = self.dbr.select("SELECT cameName FROM camera_frame_coordinates WHERE status = 1")
                if rows:
                    self.camera_list = [r[0] for r in rows if r and r[0]]
            except Exception as e:
                print(f"Error querying cameras with lines: {e}")

        self.clear_line()

    def clear_line(self):
        main_layout = QVBoxLayout()
        buttonHeight = 30
        buttonWidth = 75
        self.button_layout = QHBoxLayout()
        self.submit_button = QPushButton("Submit")
        self.submit_button.setStyleSheet("background-color: green; color: white;")
        self.submit_button.setFixedHeight(buttonHeight)
        self.submit_button.setFixedWidth(buttonWidth)
        self.submit_button.clicked.connect(self.submit)
        self.button_layout.addWidget(self.submit_button)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setStyleSheet("background-color: red; color: white;")
        self.cancel_button.setFixedHeight(buttonHeight)
        self.cancel_button.setFixedWidth(buttonWidth)
        self.cancel_button.clicked.connect(self.cancel)
        self.button_layout.addWidget(self.cancel_button)

        inner_form_layout = QFormLayout()

        self.camList = QComboBox()
        self.camList.addItem("SELECT CAMERA")
        if len(self.camera_list) > 0:
            self.camList.addItems(self.camera_list)

        self.roiList = QComboBox()
        self.camList.currentTextChanged.connect(self._populate_rois_for_camera)

        inner_form_layout.addRow("CAMERA NAME:", self.camList)
        inner_form_layout.addRow("ROI ZONE:", self.roiList)
        main_layout.addLayout(inner_form_layout)
        main_layout.addLayout(self.button_layout)
        self.setLayout(main_layout)

        if len(self.camera_list) == 1:
            self.camList.setCurrentIndex(1)
        else:
            self._populate_rois_for_camera(self.camList.currentText())

    def _populate_rois_for_camera(self, cam_name):
        self.roiList.clear()
        rois = self.camera_roi_map.get(cam_name, [])
        if not rois:
            self.roiList.addItem("ALL ROIs", None)
            return
        self.roiList.addItem(f"ALL ROIs ({len(rois)})", None)
        for entry in rois:
            self.roiList.addItem(entry.get("name", entry.get("id", "ROI")), entry.get("id"))

    def submit(self):
        if self.camList.currentText() == "SELECT CAMERA":
            QMessageBox.warning(self, "Selection Required", "Please select a camera from the list.")
            return
        self.accept()

    def cancel(self):
        self.reject()

    def getCameraName(self):
        camera_name = self.camList.currentText()
        return camera_name

    def getSelectedRoiId(self):
        return self.roiList.currentData()


class DrawableLabel(QWidget):
    def __init__(self):
        super(DrawableLabel, self).__init__()
        self.VLayout = QVBoxLayout()
        self.label_image = QLabel("Live Frame Ramesh")
        self.VLayout.addWidget(self.label_image)
        self.setLayout(self.VLayout)


class CameraMgr(QtWidgets.QWidget, Ui_AddCamera):
    def __init__(self, dbr, cameraList, cameraSelectionList, configData, parent=None):
        super(CameraMgr, self).__init__(parent)
        print("CameraMgr constructor is called")
        self.selected_camera = cameraSelectionList
        self.cameraConf = None
        self.setupUi(self)
        self.setWindowTitle("Camera Details")
        desktop = QApplication.desktop()
        self.desktop_width = desktop.width()
        self.desktop_height = desktop.height()
        # print("width ramesh:- ", width)
        # print("height ramesh:- ", height)
        self.configData = configData
        self.frameResolution = eval(self.configData.get_frame_resolution())
        self.telegramTokenId = self.configData.get_telegram_token_id()
        self.telegramChatId = self.configData.get_telegram_chat_id()
        self.dbr = dbr
        self.mainWdgt = parent
        self.bt1.clicked.connect(self.startCamera)
        self.bt_close.clicked.connect(self.closeui)
        self.bt_Add.clicked.connect(self.addCamera)
        self.bt_delete.clicked.connect(self.deleteCamera)
        self.bt_Edit.clicked.connect(self.editCamera)
        self.mainWdgt.clearLineButton.clicked.connect(self.remove_rectangle_box)
        self.cameraList = cameraList
        self.camerDict = {}
        self.camera_threads = {}
        self.display_cam_list()
        self.inPregress = True
        self.previousLinedCamera = 0
        self.camera_with_coordinates = dict()
        self.listOfLinedDrawnCamera = []
        self.totalBagCounted = 0
        self.is_playing_sound = False
        self.last_sound_time = 0.0
        self.last_sound_obj = ""
        self._current_sound_file = ""
        self._telegram_sending = False
        self._last_telegram_time = 0.0
        self.media_player = None
        if QMediaPlayer is not None:
            try:
                self.media_player = QMediaPlayer(self)
                self.media_player.setVolume(100)
            except Exception:
                self.media_player = None
        try:
            self.sound_time_chunk = float(self.configData.get_sound_time_chunks())
        except Exception:
            self.sound_time_chunk = 5.0
        self.dialogPop = None  # Dialog instance
        self.newPopupXY = None
        # signal.signal(signal.SIGINT, self.handle_sigint)
        self.set_right_frame()
        self.camera_and_url = dict()
        result = self.dbr.select(f"SELECT cameName,camUrl FROM camera;")
        for cam_url in result:
            self.camera_and_url[cam_url[0]] = cam_url[1]
        self.email_sender = SendEmail(self.configData)
        self.crud = CrudOperation(self.dbr, parent=self)
        initial_vid_w = self.mainWdgt.videoPlay if hasattr(self.mainWdgt, "videoPlay") else self.mainWdgt
        self.popup_mgr = AlertPopupManager(parent_widget=initial_vid_w)

        # Connect to Central Configuration Manager
        self.configData.config_reloaded.connect(self.on_config_changed)
        self.configData.model_changed.connect(self.on_model_changed)
        self.configData.camera_config_changed.connect(self.restart_all_cameras)

    def getCurrentFrame(self):
        frame = None
        currentCamera = self.mainWdgt.camList.currentText()
        for camname, Cameraobj in self.camerDict.items():

            if camname == currentCamera:
                frame = Cameraobj.orgFrame
                break
        return frame

    def set_right_frame(self):
        DetectFrameRight(self.configData, self.mainWdgt)

    def display_cam_list(self):
        DisplayCameraList(self.cameraList, self.selected_camera, self.list, on_selection_changed=self.on_camera_checkbox_changed)
        self.sync_selected_cameras_to_dropdown()

    def on_camera_checkbox_changed(self, state=None):
        self.sync_selected_cameras_to_dropdown()

    def sync_selected_cameras_to_dropdown(self):
        if not hasattr(self, "mainWdgt") or self.mainWdgt is None:
            return
        if not hasattr(self.mainWdgt, "camList"):
            return

        current_cam = self.mainWdgt.camList.currentText()
        self.selected_camera.clear()

        if hasattr(self, "list") and self.list.model() is not None:
            for row in range(self.list.model().rowCount()):
                index = self.list.model().index(row, 0)
                widget = self.list.indexWidget(index)
                if widget and hasattr(widget, "cbutton") and widget.cbutton.isChecked():
                    item = self.list.model().itemFromIndex(index)
                    if item and item.text():
                        cname = item.text()
                        if cname not in self.selected_camera:
                            self.selected_camera.append(cname)

        self.mainWdgt.camList.blockSignals(True)
        self.mainWdgt.camList.clear()
        self.mainWdgt.camList.addItem("Select Camera")
        for cname in self.selected_camera:
            self.mainWdgt.camList.addItem(cname)

        idx = self.mainWdgt.camList.findText(current_cam)
        if idx > 0:
            self.mainWdgt.camList.setCurrentIndex(idx)
        elif self.mainWdgt.camList.count() > 1:
            self.mainWdgt.camList.setCurrentIndex(1)
        else:
            self.mainWdgt.camList.setCurrentIndex(0)
        self.mainWdgt.camList.blockSignals(False)

    def startCamera(self):

        widget_to_remove = self.mainWdgt.SubLayout.itemAt(0).widget()  # Get the widget at index 0
        self.mainWdgt.SubLayout.removeWidget(widget_to_remove)  # Remove the widget from the layout
        widget_to_remove.deleteLater()
        new_widget = DrawableLabel()
        self.mainWdgt.SubLayout.insertWidget(0, new_widget, 83)  # Insert at index 0
        if hasattr(self, "popup_mgr") and self.popup_mgr is not None:
            target_label = getattr(new_widget, "label_image", new_widget)
            self.popup_mgr.attach_to_widget(target_label)
        self.multiCoordinatesOfFrames = self.dbr.select(
            "select id, cameName, roi_data from camera_frame_coordinates where status=1")
        self.camera_with_roi = {}
        all_box = []
        if self.multiCoordinatesOfFrames:
            for row in self.multiCoordinatesOfFrames:
                try:
                    if row and len(row) > 2 and row[2] and str(row[2]).strip() not in ('', '""', "''", "None"):
                        try:
                            import json
                            parsed_roi = json.loads(row[2])
                        except Exception:
                            parsed_roi = ast.literal_eval(row[2])
                        cam_name = row[1]
                        self.camera_with_roi[cam_name] = [parsed_roi]
                        if not all_box:
                            all_box = [parsed_roi]
                except Exception as e:
                    print(f"Error parsing roi_data: {e}")

        ##
        self.coordinatesOfFrames = self.dbr.select(
            "select id, cameName, xy, x1y1  from camera_frame_coordinates where status=1")
        ##
        self.camera_with_coordinates.clear()

        if self.coordinatesOfFrames:
            for data in self.coordinatesOfFrames:
                try:
                    if data and len(data) > 3 and data[2] and data[3] and str(data[2]).strip() not in ('', '""', "''") and str(data[3]).strip() not in ('', '""', "''"):
                        self.camera_with_coordinates[data[1]] = [ast.literal_eval(data[2]), ast.literal_eval(data[3])]
                except Exception as e:
                    print(f"Error parsing coordinates: {e}")

        try:
            for camname, Cameraobj in self.camerDict.items():

                self.camerDict[camname].progress.disconnect(self.setDisplayFrame)
        except:
            pass

        self.selected_camera.clear()

        first_item = self.mainWdgt.clearLine.itemText(0)  # Get the text of the first item
        self.mainWdgt.clearLine.clear()  # Clear all items
        self.mainWdgt.clearLine.addItem(first_item)

        # Synchronize camList with ONLY the selected/activated camera(s)
        self.sync_selected_cameras_to_dropdown()

        updated_cam_list = []
        for camdata in self.cameraList:
            cam_name = camdata[1]
            new_status = 1 if cam_name in self.selected_camera else 0
            try:
                self.dbr.execute(f"UPDATE camera SET status = {new_status} WHERE cameName = '{cam_name}'")
            except Exception as e:
                print(f"Failed to update status for {cam_name}: {e}")
            item_list = list(camdata)
            if len(item_list) > 4:
                item_list[4] = new_status
            updated_cam_list.append(tuple(item_list))
        self.cameraList = updated_cam_list

        try:
            self.stopCamera()

            for camdata in self.cameraList:
                if camdata[1] in self.selected_camera:
                    try:
                        cameraCoordinate = self.camera_with_coordinates[camdata[1]]
                    except:
                        cameraCoordinate = None
                    cam_box = self.camera_with_roi.get(camdata[1], [])
                    self.camerDict[camdata[1]] = Camera(camdata[0], camdata[1], camdata[2], camdata[3], self.configData,
                                                        self.mainWdgt,
                                                        self.dbr,
                                                        cam_box,
                                                        cameraCoordinate)
            self.listOfLinedDrawnCamera.clear()
            self.camera_threads.clear()

            for camname, Cameraobj in self.camerDict.items():

                if camname in self.camera_with_coordinates or (camname in self.camera_with_roi and self.camera_with_roi[camname]):
                    if camname not in self.listOfLinedDrawnCamera:
                        self.listOfLinedDrawnCamera.append(camname)
                    self.mainWdgt.clearLine.addItem(camname)
                thread = QThread(parent=self)
                self.camera_threads[camname] = thread
                Cameraobj.moveToThread(thread)
                thread.started.connect(Cameraobj.load_network_stream)
                Cameraobj.finished.connect(thread.quit)
                Cameraobj.finished.connect(Cameraobj.deleteLater)
                thread.finished.connect(thread.deleteLater)
                Cameraobj.progress.connect(self.setDisplayFrame)
                thread.start()

            self.previousLinedCamera = len(self.listOfLinedDrawnCamera) + 1
            self.close()

        except Exception as e:
            print(f"Please select the camera first.{e}")

    def configCamera(self):
        self.display_cam_list()
        self.show()
        self.raise_()
        self.activateWindow()

    def config_camera(self):
        self.cameraList.clear()
        data = self.dbr.select("select id, cameName, camUrl, location, status from camera")
        for i, row in enumerate(data):
            self.cameraList.append(row)
        for camname, Cameraobj in self.camerDict.items():
            try:
                self.camerDict[camname].progress.disconnect(self.setDisplayFrame)
            except Exception:
                pass
        self.display_cam_list()
        self.closeui()
        # print("going to start the camera again....")
        # self.startCamera()
        # self.bt1.click()
        # print("Camera already started......")

    def remove_rectangle_box(self):
        try:
            cameras_with_lines = list(self.listOfLinedDrawnCamera)
            camera_roi_map = {}
            if self.dbr:
                try:
                    rows = self.dbr.select("SELECT cameName, xy, x1y1, roi_data FROM camera_frame_coordinates WHERE status = 1")
                    if rows:
                        for r in rows:
                            if r and r[0]:
                                cname = r[0]
                                if cname not in cameras_with_lines:
                                    cameras_with_lines.append(cname)
                                camera_roi_map[cname] = parse_roi_entries(
                                    xy_val=r[1] if len(r) > 1 else None,
                                    x1y1_val=r[2] if len(r) > 2 else None,
                                    roi_data_val=r[3] if len(r) > 3 else None,
                                    camera_name=cname,
                                )
                except Exception as e:
                    print(f"Error checking camera frame coordinates: {e}")

            for cname in cameras_with_lines:
                if cname not in camera_roi_map:
                    raw_roi = getattr(self, "camera_with_roi", {}).get(cname)
                    raw_xy = self.camera_with_coordinates.get(cname)
                    camera_roi_map[cname] = parse_roi_entries(
                        xy_val=raw_xy[0] if raw_xy and len(raw_xy) >= 2 else None,
                        x1y1_val=raw_xy[1] if raw_xy and len(raw_xy) >= 2 else None,
                        roi_data_val=raw_roi,
                        camera_name=cname,
                    )

            if not cameras_with_lines:
                QMessageBox.information(self, "Information", "No drawn lines or ROI boxes exist to remove.")
                return

            dialogOperation = DeleteLineDialog(cameras_with_lines, dbr=self.dbr, camera_roi_map=camera_roi_map)
            if dialogOperation.exec_() == QDialog.Accepted:
                camera_name = dialogOperation.getCameraName()
                if not camera_name or camera_name == "SELECT CAMERA":
                    return

                selected_roi_id = dialogOperation.getSelectedRoiId()
                existing_entries = list(camera_roi_map.get(camera_name, []))
                target_label = "ALL ROIs"
                if selected_roi_id is not None:
                    for e in existing_entries:
                        if e.get("id") == selected_roi_id:
                            target_label = e.get("name", selected_roi_id)
                            break

                close_dialog = QMessageBox()
                close_dialog.setIcon(QMessageBox.Question)
                close_dialog.setWindowTitle('Confirm Removal')
                close_dialog.setText(f"Are you sure you want to remove '{target_label}' from {camera_name}?")
                close_dialog.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
                result = close_dialog.exec_()
                if result == QMessageBox.Ok:
                    remaining = (
                        [e for e in existing_entries if e.get("id") != selected_roi_id]
                        if selected_roi_id is not None
                        else []
                    )

                    if not remaining:
                        self.dbr.insert(
                            "UPDATE camera_frame_coordinates SET status = 0, xy = %s, x1y1 = %s, roi_data = %s WHERE cameName = %s",
                            ('""', '""', '""', camera_name),
                        )
                        if camera_name in self.camerDict:
                            self.camerDict[camera_name].remove_roi_entry(None, [])
                        else:
                            MultiPTZROITracker(camera_name=camera_name).delete_all_camera_refs_from_disk(roi_entries=existing_entries)

                        if self.previousLinedCamera > 0:
                            self.previousLinedCamera -= 1
                        if camera_name in self.listOfLinedDrawnCamera:
                            self.listOfLinedDrawnCamera.remove(camera_name)
                        if hasattr(self, "camera_with_roi") and camera_name in self.camera_with_roi:
                            del self.camera_with_roi[camera_name]
                        if camera_name in self.camera_with_coordinates:
                            del self.camera_with_coordinates[camera_name]
                        idx = self.mainWdgt.clearLine.findText(camera_name)
                        if idx != -1:
                            self.mainWdgt.clearLine.removeItem(idx)
                        QMessageBox.information(self, "Success", f"All ROIs removed successfully for {camera_name}.")
                    else:
                        xy_str, x1y1_str, roi_json = serialize_roi_entries(remaining)
                        self.dbr.insert(
                            "UPDATE camera_frame_coordinates SET status = 1, xy = %s, x1y1 = %s, roi_data = %s WHERE cameName = %s",
                            (xy_str, x1y1_str, roi_json, camera_name),
                        )
                        if hasattr(self, "camera_with_roi"):
                            self.camera_with_roi[camera_name] = [json.loads(roi_json)]
                        tw_rem = [e for e in remaining if e.get("kind") == "tripwire"]
                        if tw_rem and len(tw_rem[0]["points"]) >= 2:
                            self.camera_with_coordinates[camera_name] = [tw_rem[0]["points"][0], tw_rem[0]["points"][1]]
                        else:
                            self.camera_with_coordinates.pop(camera_name, None)

                        if camera_name in self.camerDict:
                            self.camerDict[camera_name].remove_roi_entry(selected_roi_id, remaining)
                        else:
                            tmp = MultiPTZROITracker(camera_name=camera_name)
                            tmp.set_rois(existing_entries, save_to_disk=False)
                            tmp.remove_roi(selected_roi_id, delete_orphan_ref=True)
                        QMessageBox.information(
                            self,
                            "Success",
                            f"Removed '{target_label}' from '{camera_name}'. Remaining ROIs: {len(remaining)}.",
                        )
        except Exception as e:
            print(f"Error during remove_rectangle_box: {e}")
            QMessageBox.critical(self, "Error", f"Failed to remove ROI box: {e}")

    def alert_beep(self, ob_nm):
        try:
            if not ob_nm:
                return

            sound_chunk = getattr(self, 'sound_time_chunk', 5.0)
            if hasattr(self, 'configData') and hasattr(self.configData, 'get_sound_time_chunks'):
                try:
                    sound_chunk = float(self.configData.get_sound_time_chunks())
                except Exception:
                    pass

            current_time = time.time()
            if (current_time - getattr(self, 'last_sound_time', 0.0)) < sound_chunk:
                return

            base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            alerts_dir = os.path.join(base_dir, "Detection", "alerts")
            if not os.path.exists(alerts_dir):
                alerts_dir = os.path.join(os.getcwd(), "Detection", "alerts")

            animal_sound = os.path.join(alerts_dir, "animal_sound.mp3")
            human_sound = os.path.join(alerts_dir, "human_sound.mp3")

            nm = str(ob_nm).lower()
            is_human = any(h in nm for h in ("human", "person", "man", "woman"))
            is_animal = any(a in nm for a in ("animal", "dog", "cat", "bird", "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe"))

            sound_file = None
            if is_human and os.path.exists(human_sound):
                sound_file = human_sound
            elif is_animal and os.path.exists(animal_sound):
                sound_file = animal_sound
            else:
                for token in nm.split("|"):
                    clean_token = token.strip()
                    custom_path = os.path.join(alerts_dir, f"{clean_token}.mp3")
                    if os.path.exists(custom_path):
                        sound_file = custom_path
                        break
                if not sound_file:
                    if os.path.exists(animal_sound):
                        sound_file = animal_sound
                    elif os.path.exists(human_sound):
                        sound_file = human_sound

            if not sound_file or not os.path.exists(sound_file):
                return

            self.last_sound_time = current_time
            self.last_sound_obj = str(ob_nm)
            print(f"Sound Alert Triggered! | Object Name: {ob_nm}")

            played = False
            if hasattr(self, 'media_player') and self.media_player is not None and QMediaContent is not None and QUrl is not None:
                try:
                    self._current_sound_file = sound_file
                    self.media_player.setMedia(QMediaContent(QUrl.fromLocalFile(sound_file)))
                    self.media_player.setVolume(100)
                    self.media_player.play()
                    played = True
                except Exception:
                    played = False

            if not played:
                def _play_fallback(p):
                    try:
                        playsound(p, block=True)
                    except Exception:
                        try:
                            import winsound
                            winsound.PlaySound(p, winsound.SND_FILENAME | winsound.SND_ASYNC)
                        except Exception:
                            pass
                threading.Thread(target=_play_fallback, args=(sound_file,), daemon=True).start()
        except Exception:
            pass

    def saveDetectedData(self, image, cName, objName):
        try:
            if image is None:
                return

            base_dir = self.configData.get_detected_frame_path() if hasattr(self, "configData") and self.configData else r".\DetectedData"
            if not base_dir:
                base_dir = r".\DetectedData"

            today_str = datetime.now().strftime("%d-%m-%Y")

            classes = []
            if objName:
                parts = [re.sub(r'\s*\[.*?\]', '', p).strip() for p in str(objName).split('|')]
                seen = set()
                for p in parts:
                    clean = re.sub(r'\s*[\(\[]\s*ID\s*:\s*\d+\s*[\)\]]', '', p, flags=re.IGNORECASE).strip()
                    clean = re.sub(r'[^a-zA-Z0-9_\- ]', '', clean).strip()
                    if clean and clean.lower() not in seen:
                        seen.add(clean.lower())
                        classes.append(clean.capitalize())
            if not classes:
                classes = ["DetectedObjects"]

            clean_cam = re.sub(r'[^a-zA-Z0-9_\-]', '_', str(cName)).strip('_')
            if not clean_cam:
                clean_cam = "Camera"
            time_str = datetime.now().strftime("%H_%M_%S_%f")[:12]

            img_copy = image.copy()

            def _save_task(target_img, target_classes, target_cam, t_str, dt_str, root_path):
                try:
                    for cls in target_classes:
                        cls_dir = os.path.join(root_path, dt_str, cls)
                        os.makedirs(cls_dir, exist_ok=True)
                        filename = f"{target_cam}_{t_str}.jpg"
                        out_path = os.path.join(cls_dir, filename)
                        cv2.imwrite(out_path, target_img, [cv2.IMWRITE_JPEG_QUALITY, 90])
                except Exception as se:
                    print(f"Error saving detected image to {root_path}: {se}")

            threading.Thread(
                target=_save_task,
                args=(img_copy, classes, clean_cam, time_str, today_str, base_dir),
                daemon=True
            ).start()
        except Exception as e:
            print(f"Error in saveDetectedData: {e}")

    def insertImageIntoDB(self, image, cName, objName):
        # Convert OpenCV image (BGR) to PIL (RGB)
        image_rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        pil_img = Image.fromarray(image_rgb)

        # Step 1: Resize if image is too large (optional)
        max_width = 800
        max_height = 600
        pil_img.thumbnail((max_width, max_height))

        # Step 2: Compress image to target size (~100–120 KB)
        quality = 95
        while True:
            # Save to memory buffer
            buffer = io.BytesIO()
            pil_img.save(buffer, format="JPEG", quality=quality)
            size_kb = len(buffer.getvalue()) / 1024

            if size_kb <= 120 or quality <= 40:
                break  # stop when under 120 KB or too low quality
            quality -= 5  # reduce quality gradually


        # Step 3: Get bytes for DB insert
        objimg = buffer.getvalue()

        # Step 4: Get current date and time
        today = datetime.today()
        current_date = today.strftime("%d.%m.%Y")
        current_time = today.strftime("%H:%M:%S")

        if objName:
            import re
            parts = [re.sub(r'\s*\[.*?\]', '', p).strip() for p in str(objName).split('|')]
            seen = set()
            cleaned_parts = []
            for p in parts:
                p_clean = re.sub(r'\s*[\(\[]\s*ID\s*:\s*\d+\s*[\)\]]', '', p, flags=re.IGNORECASE).strip()
                if p_clean and p_clean not in seen:
                    seen.add(p_clean)
                    cleaned_parts.append(p_clean)
            if cleaned_parts:
                objName = " | ".join(cleaned_parts)

        data_01 = ("Entry", cName, objName, current_date, current_time, objimg)
        sql_insert_blob_query_01 = """INSERT INTO detection(camloc, camera, objectname, date, time, snapshot) 
                                      VALUES (%s, %s, %s, %s, %s, %s)"""
        self.dbr.insert(sql_insert_blob_query_01, data_01)
        self.alert_beep(objName)
        self.saveDetectedData(image, cName, objName)

    def showNewCount(self, totalCount, currentCamera, objectName):
        objectPopupLayout = self.mainWdgt.FrmRecogt.layout().itemAt(0).layout().itemAt(0).layout().itemAt(0).widget()
        objectPopupLayout.info_label.setText(f"{totalCount}")
        cameraPoputLayout = self.mainWdgt.FrmRecogt.layout().itemAt(0).layout().itemAt(1).layout().itemAt(0).widget()
        cameraPoputLayout.info_label.setText(f"{currentCamera}")

    def insertImageIntoFolder(self, save_img_path, detected_image):
        cv2.imwrite(save_img_path, detected_image)

    def setDisplayFrame(self):
        camCount = self.mainWdgt.camList.count()
        if camCount > 1:
            camname = self.mainWdgt.camList.currentText()
            if camname in self.camerDict:
                frame = self.camerDict[camname].get_frame()
                if frame is not None:
                    target_w, target_h = int(self.frameResolution[0]), int(self.frameResolution[1])
                    resized_disp = cv2.resize(frame, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
                    rgb_disp = cv2.cvtColor(resized_disp, cv2.COLOR_BGR2RGB)
                    h_d, w_d, ch_d = rgb_disp.shape
                    img = QImage(rgb_disp.data, w_d, h_d, ch_d * w_d, QImage.Format_RGB888)
                    pix = QPixmap.fromImage(img)


                    self.mainWdgt.SubLayout.layout().itemAt(0).setAlignment(Qt.AlignCenter)
                    active_label = self.mainWdgt.SubLayout.layout().itemAt(0).widget().label_image
                    active_label.setObjectName(f"{camname}")
                    active_label.setPixmap(pix)
                    if hasattr(self, "popup_mgr") and self.popup_mgr is not None:
                        if self.popup_mgr.target_widget != active_label:
                            self.popup_mgr.attach_to_widget(active_label)
                        self.popup_mgr.bring_to_front()

            for camname in self.camerDict:
                frame = self.camerDict[camname].get_all_frame_label()
                ob_na = self.camerDict[camname].get_object_name()
                if frame is not None:
                    bag_count = self.camerDict[camname].get_bag_unique_bag_count()



                    if not bag_count:
                        continue
                    resized_frame = cv2.resize(frame, (340, 300), interpolation=cv2.INTER_LINEAR)
                    rgb_alert = cv2.cvtColor(resized_frame, cv2.COLOR_BGR2RGB)
                    h_a, w_a, ch_a = rgb_alert.shape
                    pix = QPixmap.fromImage(QImage(rgb_alert.data, w_a, h_a, ch_a * w_a, QImage.Format_RGB888))








                    self.totalBagCounted += 1

                    self.showNewCount(self.totalBagCounted, camname, ob_na)
                    self.insertImageIntoDB(frame, camname, ob_na)
                    if ob_na:
                        try:
                            cwd = os.getcwd()
                            cn = re.sub(r'(?<=[A-Za-z]) (?=\d)|(?<=\d) (?=[A-Za-z])', '_', camname).strip()
                            zone_dir = os.path.join(cwd, "RestrictedZone", cn)
                            os.makedirs(zone_dir, exist_ok=True)
                            photo_path = os.path.join(zone_dir, "temp_cropped.jpg")
                            if frame is not None and not os.path.exists(photo_path):
                                cv2.imwrite(photo_path, frame, [cv2.IMWRITE_JPEG_QUALITY, 50])

                            regdt = datetime.now().strftime("%d-%m-%Y %H:%M:%S")
                            message = f"Zone Intrusion Alert!\nObject: {ob_na}\nDate & Time: {regdt}\nLocation: {cn}"

                            # Run Telegram sender in background with cooldown matching alert interval
                            if self.telegramTokenId and self.telegramChatId:
                                now_t = time.time()
                                tg_cooldown = getattr(self, 'sound_time_chunk', 5.0)
                                if (now_t - getattr(self, '_last_telegram_time', 0.0) >= tg_cooldown) and not getattr(self, '_telegram_sending', False):
                                    self._last_telegram_time = now_t
                                    self._telegram_sending = True
                                    self.telegram_thread = TelegramSender(self.telegramTokenId, self.telegramChatId, photo_path, message)
                                    def _on_telegram_done(success):
                                        self._telegram_sending = False
                                        if success:
                                            print("Telegram sent: True")
                                    self.telegram_thread.finished.connect(_on_telegram_done)
                                    self.telegram_thread.start()
                        except Exception as te:
                            self._telegram_sending = False
                            print(f"Error sending Telegram alert: {te}")

                    # Inside the grid boxes, pass ONLY the detection frames
                    DisplayFrame.setImageBottomFrame(self, pix)
                    DisplayFrame.setImageRightFrame(self, pix, camname, ob_na)

                    # Trigger compact floating popup alert on live video stream
                    if hasattr(self, "popup_mgr") and self.popup_mgr is not None:
                        try:
                            current_viewing_cam = str(self.mainWdgt.camList.currentText()).strip()
                            if not current_viewing_cam or current_viewing_cam == "Select Camera" or camname.strip() == current_viewing_cam:
                                active_vid_widget = self.mainWdgt.SubLayout.itemAt(0).widget()
                                target_vid_label = getattr(active_vid_widget, "label_image", active_vid_widget)
                                if self.popup_mgr.target_widget != target_vid_label:
                                    self.popup_mgr.attach_to_widget(target_vid_label)

                                alerts = []
                                if hasattr(self.camerDict[camname], "get_pending_alerts"):
                                    alerts = self.camerDict[camname].get_pending_alerts()

                                if not alerts and ob_na:
                                    alerts = [{
                                        "id": 0,
                                        "class_name": ob_na.split()[0] if ob_na else "Object",
                                        "title": f"{ob_na.split()[0] if ob_na else 'Object'} Detected",
                                        "conf": 0.92,
                                        "zone": "Restricted Area",
                                        "crop": None,
                                        "time": datetime.now().strftime("%H:%M:%S"),
                                        "camera_name": camname
                                    }]

                                for alert_item in alerts:
                                    self.popup_mgr.show_alert(alert_item)
                        except Exception as pe:
                            print(f"Error displaying alert popup: {pe}")

        else:
            print("Please select the camera first.")

    def closeui(self):
        self.sync_selected_cameras_to_dropdown()
        self.close()

    def addCamera(self):
        self.crud.add_camera(self.camera_and_url)

    def deleteCamera(self):
        self.crud.delete_camera(self.camera_and_url)

    def editCamera(self):
        self.crud.edit_camera(self.camera_and_url)

    def stopCamera(self):
        for camname, Cameraobj in list(self.camerDict.items()):
            try:
                if hasattr(Cameraobj, "stop"):
                    Cameraobj.stop()
                else:
                    Cameraobj.online = False
                Cameraobj.progress.disconnect()
            except Exception:
                pass
        for camname, thread in list(self.camera_threads.items()):
            try:
                if thread and thread.isRunning():
                    thread.quit()
                    thread.wait(1500)
            except Exception:
                pass
        if hasattr(self, 'media_player') and self.media_player is not None:
            try:
                self.media_player.stop()
            except Exception:
                pass
        self.camera_threads.clear()
        self.camerDict.clear()
        import gc
        gc.collect()

    def restart_all_cameras(self):
        print("Safely stopping and restarting all configured cameras without manual intervention...")
        self.stopCamera()
        data = self.dbr.select("select id, cameName, camUrl, location, status from camera")
        if data:
            self.cameraList = list(data)
        self.startCamera()
        print("All configured cameras restarted.")

    def on_config_changed(self, modified, added, removed):
        print("[CameraMgr] Processing dynamic configuration changes...")
        if ("LIVE_FRAME_RESOLUTION", "WIDTH_AND_HEIGHT") in modified:
            try:
                self.frameResolution = eval(self.configData.get_frame_resolution())
                print(f"[CameraMgr] Updated frame resolution in-place to {self.frameResolution}")
            except Exception as e:
                print(f"[CameraMgr] Error updating frame resolution: {e}")

        if ("TIME_CHUNKS", "SOUND_TIME_LIMIT") in modified or ("TIME_CHUNKS", "sound_time_limit") in modified:
            try:
                self.sound_time_chunk = float(self.configData.get_sound_time_chunks())
                print(f"[CameraMgr] Dynamically updated sound alert cooldown: {self.sound_time_chunk}s")
            except Exception as e:
                print(f"[CameraMgr] Error updating sound alert cooldown: {e}")

        if ("TELEGRAM", "APITOKEN") in modified or ("TELEGRAM", "CHAT_ID") in modified:
            self.telegramTokenId = self.configData.get_telegram_token_id()
            self.telegramChatId = self.configData.get_telegram_chat_id()
            print("[CameraMgr] Updated Telegram configuration in-place.")

        # Email in-place updates
        if any(sec == "EMAIL_CONFIGRATION" for sec, k in modified):
            if hasattr(self, "email_sender") and self.email_sender:
                self.email_sender.smtp_server = self.configData.get_smpt_server()
                try:
                    self.email_sender.smtp_port = int(self.configData.get_smpt_port())
                except:
                    pass
                self.email_sender.sender_email = self.configData.get_sender_email()
                self.email_sender.sender_password = self.configData.get_sender_password()
                self.email_sender.recipient_email = self.configData.get_recipient_email()
                print("[CameraMgr] Updated Email configuration in-place.")

        # In-place updates on active camera workers
        for camname, cam_obj in self.camerDict.items():
            cam_obj.update_config_in_place(modified, added, removed)

    def on_model_changed(self, model_path, coco_path):
        print(f"[CameraMgr] Dynamically reloading model across running camera workers: {model_path}")
        for camname, cam_obj in self.camerDict.items():
            cam_obj.reload_model(model_path, coco_path)
