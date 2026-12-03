"""
Official TrackOrdinal and popular CarOrdinal lookup tables for Forza Motorsport & Forza Horizon 5/6.
Falls back cleanly to "Forza_Track_<id>" / "Forza_Car_<id>" for newly released cars/tracks.
"""

from typing import Dict

# Forza Motorsport (2023) TrackOrdinal -> Track Display Name
FORZA_TRACK_NAMES: Dict[int, str] = {
    1: "Maple Valley - Full",
    2: "Maple Valley - Short",
    3: "Suzuka Circuit - Full",
    4: "Suzuka Circuit - East",
    5: "Laguna Seca - Full",
    6: "Laguna Seca - Short",
    7: "Silverstone - Grand Prix",
    8: "Silverstone - International",
    9: "Silverstone - National",
    10: "Circuit de Spa-Francorchamps",
    11: "Kyalami Grand Prix Circuit",
    12: "Hakone - Grand Prix",
    13: "Hakone - Club",
    14: "Grand Oak Raceway - National",
    15: "Grand Oak Raceway - Club",
    16: "Mid-Ohio Sports Car Course",
    17: "Virginia International Raceway - Full",
    18: "Watkins Glen - Full",
    19: "Watkins Glen - Short",
    20: "Road America - Full",
    21: "Road America - East",
    22: "Circuit de la Sarthe (Le Mans)",
    23: "Circuit de la Sarthe - Old Mulsanne",
    24: "Nürburgring - GP",
    25: "Nürburgring - Nordschleife",
    26: "Nürburgring - Full",
    27: "Mugello Circuit - Full",
    28: "Mugello Circuit - Club",
    29: "Lime Rock Park - Full",
    30: "Indianapolis Motor Speedway - GP",
    31: "Indianapolis Motor Speedway - Oval",
    32: "Homestead-Miami Speedway - Road",
    33: "Homestead-Miami Speedway - Speedway",
    34: "Eaglerock Speedway - Oval",
    35: "Eaglerock Speedway - Club",
    36: "Circuit de Barcelona-Catalunya - GP",
    37: "Circuit de Barcelona-Catalunya - National",
    38: "Yas Marina Circuit - Full",
    39: "Yas Marina Circuit - North",
    40: "Yas Marina Circuit - South",
    41: "Hockenheimring - Full",
    42: "Hockenheimring - National",
    43: "Hockenheimring - Short",
    44: "Daytona International Speedway - Sports Car",
    45: "Daytona International Speedway - Tri-Oval",
    46: "Brands Hatch - Grand Prix",
    47: "Brands Hatch - Indy",
    48: "Sebring International Raceway - Full",
    49: "Sebring International Raceway - Short",
    50: "Michelin Raceway Road Atlanta - Full",
    51: "Michelin Raceway Road Atlanta - Short",
    52: "Sunset Peninsula Raceway - Full",
    53: "Sunset Peninsula Raceway - Club",
    54: "Mount Panorama Circuit (Bathurst)",
    55: "Autódromo José Carlos Pace (Interlagos)",
    56: "Fujimi Kaido - Full",
}

# Popular Forza CarOrdinal -> Car Name (Forza Motorsport & Forza Horizon 5/6)
FORZA_CAR_NAMES: Dict[int, str] = {
    # Porsche
    1290: "Porsche 911 GT3 RS",
    2548: "Porsche 911 GT2 RS",
    2913: "Porsche 911 GT3 R",
    3156: "Porsche 911 Carrera S",
    3350: "Porsche Taycan Turbo S",
    3520: "Porsche 911 GT3 (992)",
    3854: "Porsche 911 GT3 RS (992)",
    # Ferrari
    1653: "Ferrari 458 Italia",
    2134: "Ferrari 488 GTB",
    2642: "Ferrari 488 Pista",
    2890: "Ferrari FXX-K Evo",
    3180: "Ferrari F8 Tributo",
    3412: "Ferrari SF90 Stradale",
    3610: "Ferrari 296 GTB",
    # Lamborghini
    1710: "Lamborghini Aventador LP700-4",
    2245: "Lamborghini Huracán LP 610-4",
    2740: "Lamborghini Huracán Performante",
    3055: "Lamborghini Huracán EVO",
    3290: "Lamborghini Sesto Elemento FE",
    3545: "Lamborghini Huracán STO",
    # McLaren
    1942: "McLaren P1",
    2418: "McLaren 720S Coupe",
    2750: "McLaren Senna",
    3140: "McLaren 765LT",
    3480: "McLaren Artura",
    # Aston Martin
    2190: "Aston Martin Vulcan AMR Pro",
    2830: "Aston Martin Vantage",
    3265: "Aston Martin Valhalla Concept",
    # BMW
    1490: "BMW M3 GTR",
    2290: "BMW M4 Coupe",
    3040: "BMW M8 Competition",
    3370: "BMW M4 Competition Coupe",
    # Mercedes-AMG
    2180: "Mercedes-AMG GT R",
    2960: "Mercedes-AMG ONE",
    3440: "Mercedes-AMG GT Black Series",
    # Audi
    2210: "Audi R8 V10 plus",
    2990: "Audi R8 LMS GT3",
    3320: "Audi RS e-tron GT",
    # Nissan / Toyota / Honda / Mazda / Subaru
    1024: "Nissan Skyline GT-R V-Spec II",
    1625: "Nissan GT-R Black Edition",
    2785: "Nissan GT-R Nismo",
    3210: "Toyota GR Supra",
    3495: "Toyota GR86",
    2690: "Honda NSX-R",
    2935: "Acura NSX",
    1580: "Mazda RX-7 Spirit R",
    2460: "Subaru Impreza WRX STI",
    # Ford / Chevrolet / Dodge / Koenigsegg / Bugatti
    2110: "Ford GT",
    2815: "Ford Mustang Shelby GT500",
    3195: "Chevrolet Corvette Stingray (C8)",
    3510: "Chevrolet Corvette Z06 (C8)",
    2610: "Dodge Viper ACR",
    2725: "Koenigsegg Jesko",
    2650: "Bugatti Chiron",
    2940: "Bugatti Divo",
}


def get_forza_track_name(track_ordinal: int, is_horizon: bool) -> str:
    if is_horizon:
        return "Forza Horizon Route"
    if track_ordinal in FORZA_TRACK_NAMES:
        return FORZA_TRACK_NAMES[track_ordinal]
    return f"Forza_Track_{track_ordinal}" if track_ordinal > 0 else "Forza Circuit"


def get_forza_car_name(car_ordinal: int) -> str:
    if car_ordinal in FORZA_CAR_NAMES:
        return FORZA_CAR_NAMES[car_ordinal]
    return f"Forza_Car_{car_ordinal}" if car_ordinal > 0 else "Forza Car"
