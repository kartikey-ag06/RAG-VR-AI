"""Apply decoded logger evidence without letting an inspection overwrite it."""


def with_logger_reading(observations, reading):
    if reading is None:
        return observations
    return observations.model_copy(update={
        "ble_temp_c": reading["max_recorded_c"],
        "ble_excursion": observations.ble_excursion or reading["excursion"],
    })
