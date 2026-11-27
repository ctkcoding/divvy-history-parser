This repo should cover two main parts. one is simple and the other has a few linked uses

1. a browser extention to extract ride history data from divvy website
2. a server side app that runs in a docker or podman container and serves a web ui to let me:
- upload the file output by the extension
- use uploaded data to clean up the ride history data and normalize it into a db file
- allow me to set custom names for different start and stop locations (ie home, work, beach, etc)
- custom names should be able to have multiple stations per name since multiple stations can all be near one real-world landmark
- auto collect routes in a list by shared start and/or end point using custom names or unmapped raw locations by frequency
- a review page that will allow me to strike routes from future needs
-- ie something i don't need anymore because i wouldn't commute there (campbell to uptown)
-- something i could just walk or use my own instead
- a placeholder to let me calculate the cost for future rides over the course of a year. I will provide detail on how rates are calculated when we get to this implementation