from .arvada import ArvadaCollector
from .aurora import AuroraCollector
from .douglas_county import DouglasCountyCollector
from .larimer_county import LarimerCountyCollector
from .pikes_peak import PikesPeakCollector

COLLECTORS = [AuroraCollector(), PikesPeakCollector(), DouglasCountyCollector(), ArvadaCollector(), LarimerCountyCollector()]
