# TMDb Cinema Graph Experiment

A client for [The Movie Database (TMDb)](https://www.themoviedb.org) API, with
a database cache, for building graphs of films and the people who made them.
It is the home of the TMDb client the
[Cinema Game](https://github.com/ChiPowers/cinema_game) uses, which was
previously part of [Art Graph](https://github.com/newexo/artist-graph).

## Setup

```bash
conda create -n tmdb-graph python=3.12
conda activate tmdb-graph
pip install poetry==2.5.1
poetry install
```

## Development

`make check` runs the formatting check, the linter and the tests, as CI does.
`make format` fixes formatting and import order. The other targets, and the
conventions they enforce, come from [the template](https://github.com/newexo/template)
this project was created from; its README explains them.
