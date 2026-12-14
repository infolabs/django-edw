from django.contrib.sitemaps import Sitemap
from edw.models.entity import EntityModel


class EntitiesSitemap(Sitemap):
    changefreq = 'weekly'
    priority = 0.7
    i18n = True

    def items(self):
        return EntityModel.objects.all()
