from .arvada import ArvadaCollector
from .aurora import AuroraCollector
from .boulder import BoulderCollector
from .denver import DenverCollector
from .douglas_county import DouglasCountyCollector
from .fort_collins import FortCollinsCollector
from .larimer_county import LarimerCountyCollector
from .pikes_peak import PikesPeakCollector

COLLECTORS = [AuroraCollector(), PikesPeakCollector(), DouglasCountyCollector(), ArvadaCollector(), LarimerCountyCollector(), BoulderCollector(), FortCollinsCollector(), DenverCollector()]
