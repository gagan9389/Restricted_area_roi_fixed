from PyQt5.QtCore import *
from .objectdetection import ObjectDet


class FaceRecog(QObject):
    def __init__(self):
        super(FaceRecog, self).__init__()

    def getFinalLabelImage(self, model, names, dt, im, im0s, tracker, line_coordinate=None, bag_got=0, object_list=None, thres_h=0.1, truck_thres=0.85, MC_box=None, person_lmt_cnt=0, ptz_out_of_view=False):
        img = ObjectDet.extract_faces(model, names, dt, im, im0s, tracker, line_coordinate, bag_got, object_list, thres_h, truck_thres, MC_box, person_lmt_cnt, ptz_out_of_view=ptz_out_of_view)
        return img

    def ExtractDeviceModelDataset(self, source, myModel, coco):
        device_and_model = ObjectDet.get_model(myModel, coco)
        device = device_and_model[0]
        model = device_and_model[1]

        stride, names, pt = model.stride, model.names, model.pt
        imgsz = ObjectDet.find_img_size(stride)  # check image size
        dataset = ObjectDet.get_dataset(source, imgsz, stride, pt)
        dt = ObjectDet.get_profile(device)
        return device, model, dataset, dt
