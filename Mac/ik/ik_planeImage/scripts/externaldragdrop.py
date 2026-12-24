"""Houdini calls dropAccept(file_list) here when files from another application are dropped on its
window. ik_planeImage takes the images dropped on a Network Editor and passes the rest on to the
next externaldragdrop.py on HOUDINI_PATH (OD Tools). See ik_planeImage/drop.py."""
import ik_planeImage.drop


def dropAccept(file_list):
    return ik_planeImage.drop.dropAccept(file_list)
