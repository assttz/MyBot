import glob
from os.path import basename, dirname, isfile

from FallenRobot import LOAD, LOGGER, NO_LOAD


def __list_all_modules():
    # Quét toàn bộ file .py trong thư mục modules (trừ __init__.py)
    mod_paths = glob.glob(dirname(__file__) + "/*.py")
    all_modules = sorted(
        basename(f)[:-3]
        for f in mod_paths
        if isfile(f) and f.endswith(".py") and not f.endswith("__init__.py")
    )

    load_list = [m.strip() for m in (LOAD or []) if m and m.strip()]
    no_load_set = {m.strip() for m in (NO_LOAD or []) if m and m.strip()}

    if load_list or no_load_set:
        if load_list:
            invalid_mods = [m for m in load_list if m not in all_modules]
            if invalid_mods:
                LOGGER.warning(
                    "Các module không tồn tại trong danh sách LOAD (đã bỏ qua): %s",
                    ", ".join(invalid_mods),
                )

            valid_load = []
            for m in load_list:
                if m in all_modules and m not in valid_load:
                    valid_load.append(m)

            remaining = [m for m in all_modules if m not in valid_load]
            to_load = valid_load + remaining
        else:
            to_load = all_modules

        if no_load_set:
            LOGGER.info("Bỏ qua không nạp các module: %s", sorted(no_load_set))
            return [item for item in to_load if item not in no_load_set]

        return to_load

    return all_modules


ALL_MODULES = __list_all_modules()
LOGGER.info("Danh sách module sẽ nạp: %s", str(ALL_MODULES))
__all__ = ALL_MODULES + ["ALL_MODULES"]
