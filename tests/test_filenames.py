import unittest

from smartrename import filenames


class Parse(unittest.TestCase):
    def movie(self, stem, title, year):
        info = filenames.parse(stem)
        self.assertEqual((info["type"], info["title"], info["year"]), ("movie", title, year), stem)

    def episode(self, stem, show, season, episodes, ep_title=None):
        info = filenames.parse(stem)
        self.assertEqual((info["type"], info["title"], info["season"], info["episode"], info["episode_title"]),
                         ("episode", show, season, episodes, ep_title), stem)

    def test_movies(self):
        self.movie("Inception.2010.1080p.BluRay.x264-GRP", "Inception", 2010)
        self.movie("Blade Runner 2049 (2017) 1080p", "Blade Runner 2049", 2017)
        self.movie("2012.2009.1080p.BluRay", "2012", 2009)
        self.movie("The Matrix 1999", "The Matrix", 1999)
        self.movie("Inception (2010)", "Inception", 2010)
        self.movie("Movie.2010.Directors.Cut.1080p.WEB-DL.DD5.1.H.264-GRP", "Movie", 2010)
        self.movie("Mission.Impossible.-.Fallout.2018.1080p.BluRay", "Mission Impossible - Fallout", 2018)
        self.movie("Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.Atmos.DV.HDR.H.265", "Dune Part Two", 2024)
        self.movie("Se7en.1995.REMASTERED.1080p.BluRay.x265", "Se7en", 1995)

    def test_movie_without_a_year(self):
        info = filenames.parse("Some.Movie.1080p.BluRay.x264")
        self.assertEqual((info["title"], info["year"]), ("Some Movie", None))

    def test_episodes(self):
        self.episode("The.Office.US.S03E05.720p.HDTV.x264", "The Office US", 3, [5])
        self.episode("The.Office.US.S03E05.Women's.Appreciation.720p.HDTV.x264", "The Office US", 3, [5],
                     "Women's Appreciation")
        self.episode("Show.Name.S02E03E04.720p", "Show Name", 2, [3, 4])
        self.episode("Show.1x05.HDTV", "Show", 1, [5])
        self.episode("Doctor.Who.2005.S01E01.720p", "Doctor Who", 1, [1])

    def test_an_episode_title_that_looks_like_a_release_tag_survives(self):
        # "Web" must not cut the title short, or a rename would lose words
        self.episode("Show - S01E02 - The Web of Lies", "Show", 1, [2], "The Web of Lies")

    def test_long_episode_titles_are_kept_up_to_the_release_tags(self):
        self.episode("The.Mandalorian.S02E08.Chapter.16.The.Rescue.1080p.DSNP.WEB-DL.DDP5.1.Atmos.H.264-GRP",
                     "The Mandalorian", 2, [8], "Chapter 16 The Rescue")

    def test_unsure_names_return_nothing(self):
        for stem in ("random notes", "VID_20251030_142233", "holiday photos 2019 final"):
            self.assertIsNone(filenames.parse(stem), stem)

    def test_unusual_names_are_left_to_the_heavier_parser(self):
        self.assertTrue(filenames.looks_complex("[SubsPlease] Frieren - 05 (1080p)"))
        self.assertTrue(filenames.looks_complex("Show Season 2 Episode 3"))
        self.assertFalse(filenames.looks_complex("Inception.2010.1080p.BluRay"))


if __name__ == "__main__":
    unittest.main()
