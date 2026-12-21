"""od_usable: an example Analytic Library add-on. "How much of this could we really use?"

Each open dataset of a work list is judged against a need: the period, the places and whether commercial use must be
allowed. The need is the add-on's own setting (OD_USABLE_NEED_PERIOD, OD_USABLE_NEED_PLACES, OD_USABLE_NEED_COMMERCIAL,
read when Resource Explorer starts); with none set it shows what each dataset covers and asks for the need. It reads
only what Resource Explorer stored (`open_data_facts`): no portal call, no row of data.
"""
__version__ = "0.1.0"
